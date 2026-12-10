from __future__ import annotations

import json
from pathlib import Path

from app.drivers.gateway import GatewayDriver
from app.state import AgentState


def test_extra_sni_backends_in_self_steal_and_standard_modes(tmp_path: Path) -> None:
    gw_dir = tmp_path / "gateway"
    gw_dir.mkdir(parents=True)
    (gw_dir / "extra_sni.json").write_text(
        json.dumps(
            [
                {
                    "name": "local_web",
                    "sni": ["app.example.test", "www.app.example.test"],
                    "target": "127.0.0.1:8443",
                },
                {
                    # Invalid non-loopback target must be ignored
                    "name": "bad_remote",
                    "sni": ["evil.example.test"],
                    "target": "10.0.0.5:443",
                },
            ]
        ),
        encoding="utf-8",
    )

    # 1. Self-steal active (domain + LE cert present)
    le_dir = tmp_path / "letsencrypt" / "live" / "vpn.example.test"
    le_dir.mkdir(parents=True)
    (le_dir / "fullchain.pem").write_text("CERT", encoding="utf-8")
    (le_dir / "privkey.pem").write_text("KEY", encoding="utf-8")

    state = AgentState()
    state.stack.gateway.domain = "vpn.example.test"
    state.stack.gateway.self_steal = True

    gw = GatewayDriver(tmp_path, docker=None)  # type: ignore[arg-type]
    gw.render_configs(state)
    haproxy_self_steal = (gw_dir / "haproxy.cfg").read_text(encoding="utf-8")

    assert "tcp-request inspect-delay 5s" in haproxy_self_steal
    assert "tcp-request content accept if { req_ssl_hello_type 1 }" in haproxy_self_steal
    assert (
        "use_backend extra_local_web_back if { req_ssl_sni -i app.example.test } || { req_ssl_sni -i www.app.example.test }"
        in haproxy_self_steal
    )
    assert "default_backend xray_vision_back" in haproxy_self_steal
    assert "backend extra_local_web_back\n    server local_web 127.0.0.1:8443" in haproxy_self_steal
    assert "bad_remote" not in haproxy_self_steal

    nginx_cfg = (gw_dir / "nginx.conf").read_text(encoding="utf-8")
    assert "listen 80 default_server;" in nginx_cfg
    assert "server_name app.example.test www.app.example.test;" in nginx_cfg
    assert "return 301 https://$host$request_uri;" in nginx_cfg
    assert "return 301 https://vpn.example.test$request_uri;" in nginx_cfg

    # 2. Standard mode (self_steal disabled)
    state.stack.gateway.self_steal = False
    gw.render_configs(state)
    haproxy_std = (gw_dir / "haproxy.cfg").read_text(encoding="utf-8")
    assert "use_backend extra_local_web_back if" in haproxy_std
    assert "default_backend nginx_decoy_back" in haproxy_std
    assert "backend extra_local_web_back\n    server local_web 127.0.0.1:8443" in haproxy_std
