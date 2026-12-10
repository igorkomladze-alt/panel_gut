from __future__ import annotations

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.bot_api.bot_proxy import BotApiLoopbackProxy, is_allowed_bot_api_path
from app.config import Settings
from app.main import create_app
from app.ssh.config_parser import list_ssh_aliases
from app.ssh.safety import assert_target_allowed, is_forbidden_host


def test_v5_bot_api_path_filter() -> None:
    assert is_allowed_bot_api_path("/api/bot/v1/health") is True
    assert is_allowed_bot_api_path("/api/bot/v1/users?q=alice") is True
    assert is_allowed_bot_api_path("/api/clients") is False
    assert is_allowed_bot_api_path("/api/servers") is False
    assert is_allowed_bot_api_path("/api/bot/v1/../clients") is False
    assert is_allowed_bot_api_path("/api/bot/v1/%2e%2e/clients") is False
    assert is_allowed_bot_api_path("//api/bot/v1/health") is False
    assert is_allowed_bot_api_path("http://127.0.0.1:8797/api/bot/v1/health") is False


def test_v5_bot_loopback_proxy_blocks_non_bot_paths() -> None:
    proxy = BotApiLoopbackProxy("127.0.0.1", 65534)
    port = proxy.start()
    try:
        with httpx.Client(trust_env=False, timeout=5.0) as client:
            r1 = client.get(f"http://127.0.0.1:{port}/api/clients")
            assert r1.status_code == 403
            r2 = client.get(f"http://127.0.0.1:{port}/api/bot/v1/..%2fclients")
            assert r2.status_code == 403
            r3 = client.post(f"http://127.0.0.1:{port}/api/servers")
            assert r3.status_code == 403
    finally:
        proxy.stop()


def test_v1_prod_contour_isolation_in_parser_and_api(tmp_path: Path) -> None:
    import json

    from app.ssh.safety import configure_protected_hosts

    hosts = tmp_path / "protected-hosts.json"
    hosts.write_text(
        json.dumps(
            {
                "forbidden_ips": ["203.0.113.10", "203.0.113.11"],
                "forbidden_domains": ["secret.example"],
                "forbidden_aliases": ["blocked-alias"],
                "shared_hosts": [],
                "shared_project_domains": [],
            }
        ),
        encoding="utf-8",
    )
    configure_protected_hosts(hosts)
    assert is_forbidden_host("203.0.113.10") is not None
    assert is_forbidden_host("sub.secret.example") is not None
    assert is_forbidden_host("blocked-alias") is not None
    assert is_forbidden_host("198.51.100.20") is None

    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text(
        """
Host blocked-alias
    HostName 203.0.113.10
    User root

Host prod-node-alias
    HostName 203.0.113.11

Host safe-lab
    HostName 198.51.100.55
        """.strip(),
        encoding="utf-8",
    )
    entries = {e.alias: e for e in list_ssh_aliases(ssh_cfg)}
    assert entries["blocked-alias"].blocked is True
    assert entries["prod-node-alias"].blocked is True
    assert entries["safe-lab"].blocked is False

    cfg = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=ssh_cfg,
        stats_poll_interval_seconds=0,
        protected_hosts_path=hosts,
    )
    with TestClient(create_app(cfg), base_url="http://127.0.0.1:8797") as client:
        r_ip = client.post(
            "/api/servers",
            json={"name": "Bad IP", "ssh_alias": "safe-lab", "host": "203.0.113.10"},
        )
        assert r_ip.status_code == 403

        r_dom = client.post(
            "/api/servers",
            json={
                "name": "Bad Domain",
                "ssh_alias": "safe-lab",
                "host": "198.51.100.55",
                "domain": "panel.secret.example",
            },
        )
        assert r_dom.status_code == 403

        r_alias = client.post(
            "/api/servers",
            json={"name": "Bad Alias", "ssh_alias": "blocked-alias", "host": "198.51.100.55"},
        )
        assert r_alias.status_code == 403

        # Allowed test server succeeds
        r_ok = client.post(
            "/api/servers",
            json={"name": "Lab VPS", "ssh_alias": "safe-lab", "host": "198.51.100.55"},
        )
        assert r_ok.status_code == 201


def test_bot_proxy_outlives_the_bot_grant_timeout() -> None:
    from app.bot_api.bot_proxy import _UPSTREAM_TIMEOUT_SECONDS

    # The bot's apply timeout is 90s. A shorter proxy turns a slow grant into HTTP 502.
    assert _UPSTREAM_TIMEOUT_SECONDS > 90
