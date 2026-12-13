from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.monitor import poll_server_stats
from app.ssh import bootstrap as ssh_bootstrap


def _make_app_and_client(tmp_path: Path) -> tuple[Any, TestClient]:
    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text("Host test-vps\n  HostName 203.0.113.10\n  User root\n", encoding="utf-8")
    settings = Settings(
        db_path=tmp_path / "data" / "vpspanel.db",
        ssh_config_path=ssh_cfg,
        stats_poll_interval_seconds=0,
    )
    app = create_app(settings)
    return app, TestClient(app, base_url="http://127.0.0.1:8797")


def test_db_and_dir_permissions_are_restricted(tmp_path: Path) -> None:
    app, _ = _make_app_and_client(tmp_path)
    db_file = app.state.settings.db_path
    data_dir = db_file.parent

    assert stat.S_IMODE(os.stat(data_dir).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(db_file).st_mode) == 0o600


def test_installed_linux_panel_authenticates_web_and_preserves_bot_auth(tmp_path: Path) -> None:
    password_file = tmp_path / "panel-password"
    password = "b" * 64
    password_file.write_text(password + "\n", encoding="ascii")
    settings = Settings(
        db_path=tmp_path / "data" / "vpspanel.db",
        panel_password_file=password_file,
        bot_api_token="test-bot",
        enable_watchdog=False,
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8797") as client:
        assert client.get("/api/health").status_code == 200
        denied = client.get("/api/servers")
        assert denied.status_code == 401
        assert denied.headers["www-authenticate"] == 'Basic realm="GutPanel"'
        assert client.get("/").status_code == 401
        assert client.get("/api/servers", auth=("gutpanel", "wrong")).status_code == 401
        assert client.get("/api/servers", auth=("gutpanel", password)).json() == []
        assert client.get("/api/bot/v1/health", auth=("gutpanel", password)).status_code == 401
        assert client.get("/api/bot/v1/health", headers={"Authorization": "Bearer test-bot"}).status_code == 200


@pytest.mark.parametrize("contents", [None, "invalid password"])
def test_configured_panel_password_fails_closed(tmp_path: Path, contents: str | None) -> None:
    password_file = tmp_path / "panel-password"
    if contents is not None:
        password_file.write_text(contents, encoding="ascii")
    settings = Settings(db_path=tmp_path / "vpspanel.db", panel_password_file=password_file)
    with pytest.raises(RuntimeError, match="Файл пароля панели"):
        create_app(settings)


def test_csrf_and_host_guard_blocks_cross_site_mutations(tmp_path: Path) -> None:
    _, client = _make_app_and_client(tmp_path)

    # Evil Origin on mutating POST -> 403
    bad_origin = client.post(
        "/api/servers/connect-all",
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403

    # Cross-site Sec-Fetch-Site -> 403
    bad_fetch = client.post(
        "/api/integrations/bot/rotate-token",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert bad_fetch.status_code == 403

    # DNS rebinding Host -> 403
    bad_host = client.get("/api/health", headers={"Host": "rebind.evil.example:8797"})
    assert bad_host.status_code == 403

    # Valid local Origin -> allowed
    ok_origin = client.post(
        "/api/servers/connect-all",
        headers={"Origin": "http://127.0.0.1:5173", "Sec-Fetch-Site": "same-site"},
    )
    assert ok_origin.status_code == 200


def test_client_lifecycle_syncs_and_revokes_on_connected_server(tmp_path: Path) -> None:
    app, client = _make_app_and_client(tmp_path)
    srv = client.post(
        "/api/servers",
        json={"name": "Test VPS", "ssh_alias": "test-vps", "host": "203.0.113.10", "domain": "vpn.example.com"},
    ).json()

    created = client.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()
    cid = created["id"]

    # Simulate an open SSH tunnel and capture proxy calls
    calls: list[tuple[str, str, Any]] = []
    app.state.tunnels.get_local_port = lambda sid: 17701 if sid == srv["id"] else None

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: Any = None,
        timeout_override: Any = None,
    ) -> Any:
        calls.append((method, path, json_body))
        if path == "api/stack/config":
            return {"gateway": {}, "xray": {}, "hysteria2": {"port_hopping": "20000-20999"}}
        if path == "api/clients/sync":
            return {"synced": len(json_body["clients"]), "active": 0, "pruned_subscriptions": []}
        return {"ok": True}

    app.state.proxy.request = fake_request

    # 1. Disable client -> must trigger api/clients/sync and NOT publish sub for disabled client
    calls.clear()
    resp_patch = client.patch(f"/api/clients/{cid}", json={"enabled": False})
    assert resp_patch.status_code == 200
    assert resp_patch.json()["enabled"] is False
    sync_calls = [c for c in calls if c[1] == "api/clients/sync"]
    pub_calls = [c for c in calls if c[1] == "api/subscriptions/publish"]
    assert len(sync_calls) == 1
    assert sync_calls[0][2]["clients"][0]["enabled"] is False
    assert len(pub_calls) == 0

    # 2. Renew client with reset_traffic=True -> increments traffic_reset_epoch & triggers sync + publish
    calls.clear()
    resp_renew = client.post(
        f"/api/clients/{cid}/renew",
        json={"add_days": 30, "reset_traffic": True, "enable_client": True},
    )
    assert resp_renew.status_code == 200
    assert resp_renew.json()["traffic_reset_epoch"] == 1
    sync_calls = [c for c in calls if c[1] == "api/clients/sync"]
    pub_calls = [c for c in calls if c[1] == "api/subscriptions/publish"]
    assert len(sync_calls) == 1
    assert sync_calls[0][2]["clients"][0]["traffic_reset_epoch"] == 1
    assert len(pub_calls) == 1

    # 3. Delete client -> triggers api/clients/sync with empty clients list
    calls.clear()
    resp_del = client.delete(f"/api/clients/{cid}")
    assert resp_del.status_code == 200
    assert resp_del.json()["deleted"] is True
    sync_calls = [c for c in calls if c[1] == "api/clients/sync"]
    assert len(sync_calls) == 1
    assert sync_calls[0][2]["clients"] == []


@pytest.mark.asyncio
async def test_traffic_reset_epoch_survives_stale_agent_poll(tmp_path: Path) -> None:
    app, client = _make_app_and_client(tmp_path)
    srv = client.post(
        "/api/servers",
        json={"name": "Test VPS", "ssh_alias": "test-vps", "host": "203.0.113.10"},
    ).json()
    created = client.post(
        "/api/clients",
        json={"name": "bob", "duration_days": 30, "traffic_limit_gb": 1},
    ).json()
    cid = created["id"]

    # Record quota-exceeded usage
    app.state.clients_repo.record_usage(cid, up_bytes=600_000_000, down_bytes=600_000_000, online=True)
    assert app.state.clients_repo.get_client(cid).status == "quota_exceeded"

    # Reset traffic while server is offline
    renewed = client.post(
        f"/api/clients/{cid}/renew",
        json={"reset_traffic": True, "enable_client": True},
    ).json()
    assert renewed["traffic_up_bytes"] == 0
    assert renewed["traffic_down_bytes"] == 0
    assert renewed["traffic_reset_epoch"] == 1
    assert renewed["status"] == "active"

    # Server comes online and poll_server_stats receives STALE epoch=0 counters from agent
    sync_payloads: list[Any] = []
    app.state.tunnels.get_local_port = lambda sid: 17702 if sid == srv["id"] else None

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: Any = None,
        timeout_override: Any = None,
    ) -> Any:
        if path == "api/clients/stats":
            return [
                {
                    "id": cid,
                    "name": "bob",
                    "up_bytes": 600_000_000,
                    "down_bytes": 600_000_000,
                    "traffic_reset_epoch": 0,
                    "online": True,
                }
            ]
        if path == "api/clients/sync":
            sync_payloads.append(json_body)
            return {"synced": 1, "active": 1}
        return {"ok": True}

    app.state.proxy.request = fake_request

    await poll_server_stats(srv["id"], app.state.clients_repo, app.state.tunnels, app.state.proxy)

    after = app.state.clients_repo.get_client(cid)
    assert after is not None
    assert after.traffic_up_bytes == 0
    assert after.traffic_down_bytes == 0
    assert after.status == "active"
    assert len(sync_payloads) == 1
    assert sync_payloads[0]["clients"][0]["traffic_reset_epoch"] == 1


@pytest.mark.asyncio
async def test_change_ssh_port_fails_when_finalize_returns_nonzero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeProc:
        def __init__(self, rc: int, out: bytes = b"", err: bytes = b"") -> None:
            self.returncode = rc
            self._out = out
            self._err = err

        async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
            return self._out, self._err

    async def fake_check_sec(alias: str, timeout: float = 15.0) -> Any:
        return ssh_bootstrap.ServerSecurityStatus(
            ssh_alias=alias, reachable=True, ssh_ports=[22], password_auth="no", ufw_status="active"
        )

    call_idx = {"n": 0}

    async def fake_exec(*args: Any, **kwargs: Any) -> FakeProc:
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return FakeProc(0, b"PORT_ADDED\n", b"")
        if call_idx["n"] == 2:
            return FakeProc(0, b"VPSPANEL_SSH_PORT_OK\n", b"")
        return FakeProc(1, b"", b"sshd -t failed")

    monkeypatch.setattr(ssh_bootstrap, "check_vps_security_via_ssh", fake_check_sec)
    monkeypatch.setattr(ssh_bootstrap.asyncio, "create_subprocess_exec", fake_exec)

    res = await ssh_bootstrap.change_ssh_port_via_ssh("test-vps", new_port=2222, keep_old_port=False)
    assert res["ok"] is False
    assert res["keep_old_port"] is True
    assert "sshd -t failed" in str(res["message"])
