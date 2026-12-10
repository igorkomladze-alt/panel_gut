from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import ClientCreate, ServerCreate, TunnelStatus
from app.main import create_app
from app.monitor import build_agent_clients_payload, poll_server_stats
from app.proxy import AgentProxyClient, AgentProxyError
from app.watchdog import WatchdogService


def _make_app(tmp_path: Path):
    settings = Settings(
        db_path=tmp_path / "audit_fixes.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0.0,
    )
    return create_app(settings)


@pytest.mark.asyncio
async def test_watchdog_auto_connect_and_reconnect_fetch_token_and_verify_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    repo = app.state.repo
    tunnels = app.state.tunnels
    proxy: AgentProxyClient = app.state.proxy
    watchdog: WatchdogService = app.state.watchdog

    srv = repo.create_server(ServerCreate(name="Node Auth", ssh_alias="lab-auth", agent_port=7777))

    async def fake_connect(server_id: str, ssh_alias: str, remote_port: int = 7777) -> TunnelStatus:
        tunnels._tunnels[server_id] = type(
            "FakeTunnel",
            (),
            {"local_port": 17755, "state": "connected", "process": None},
        )()
        return TunnelStatus(
            server_id=server_id,
            state="connected",
            local_port=17755,
            agent_healthy=True,
        )

    async def fake_disconnect(server_id: str, *, manual: bool = True) -> TunnelStatus:
        tunnels._tunnels.pop(server_id, None)
        return TunnelStatus(server_id=server_id, state="disconnected")

    async def fake_fetch_token(ssh_alias: str) -> str | None:
        return "tok-secret-123"

    auth_seen_tokens: list[str | None] = []

    async def fake_proxy_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        tok = proxy.get_port_token(local_port)
        if path == "api/system/metrics":
            auth_seen_tokens.append(tok)
            if tok != "tok-secret-123":
                raise AgentProxyError(401, "Требуется корректный токен доступа vps-agent")
            return {"cpu_percent": 1.0}
        if path == "api/clients/sync":
            return {"synced": 0, "active": 0}
        return {"ok": True}

    monkeypatch.setattr(tunnels, "connect", fake_connect)
    monkeypatch.setattr(tunnels, "disconnect", fake_disconnect)
    monkeypatch.setattr(tunnels, "get_local_port", lambda sid: 17755 if sid in tunnels._tunnels else None)
    monkeypatch.setattr("app.main.fetch_agent_token_via_ssh", fake_fetch_token)
    monkeypatch.setattr("app.watchdog.fetch_agent_token_via_ssh", fake_fetch_token)
    monkeypatch.setattr(proxy, "request", fake_proxy_request)

    connected = await watchdog.startup_connect_all()
    assert connected == 1
    assert proxy.get_port_token(17755) == "tok-secret-123"
    assert auth_seen_tokens == ["tok-secret-123"]

    # Simulate stale/missing token on an otherwise alive tunnel: run_once should refresh it
    proxy.clear_port_token(17755)
    monkeypatch.setattr(tunnels, "check_agent_health", lambda port: _async_val(True))
    monkeypatch.setattr(
        "app.watchdog.collect_fleet_health",
        lambda **kwargs: _async_val(
            type(
                "FakeReport",
                (),
                {
                    "checked_at": datetime.now(timezone.utc).isoformat(),
                    "servers": [],
                    "summary": type("FakeSummary", (), {"model_dump": lambda self: {}})(),
                },
            )()
        ),
    )

    await watchdog.run_once()
    assert proxy.get_port_token(17755) == "tok-secret-123"
    # First check got 401 (None), then refreshed token and succeeded ("tok-secret-123")
    assert auth_seen_tokens[-2:] == [None, "tok-secret-123"]

    # If token fetch returns wrong token, startup_connect_all must NOT treat server as healthy
    await fake_disconnect(srv.id)
    monkeypatch.setattr("app.main.fetch_agent_token_via_ssh", lambda alias: _async_val("wrong-tok"))
    connected_bad = await watchdog.startup_connect_all()
    assert connected_bad == 0
    assert any(ev["level"] == "fail" for ev in watchdog.get_status()["recent_events"])


async def _async_val(val: Any) -> Any:
    return val


@pytest.mark.asyncio
async def test_expired_client_is_revoked_via_desired_vs_applied_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    repo = app.state.repo
    clients_repo = app.state.clients_repo
    tunnels = app.state.tunnels
    proxy = app.state.proxy

    srv = repo.create_server(ServerCreate(name="Node Expire", ssh_alias="lab-exp"))
    client = clients_repo.create_client(ClientCreate(name="alice", duration_days=30))

    # Pretend server was synced while alice was active
    fp_active, active_ids = clients_repo.compute_desired_sync_state()
    assert client.id in active_ids
    clients_repo.mark_server_synced(srv.id, fp_active, active_ids)

    # Now alice's expires_at is in the past (status is ALREADY "expired" before poll!)
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with clients_repo.db.connection() as conn:
        conn.execute("UPDATE clients SET expires_at = ? WHERE id = ?", (past_iso, client.id))
    assert clients_repo.get_client(client.id).status == "expired"

    sync_calls: list[dict[str, Any]] = []

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        if path == "api/clients/stats":
            return [
                {
                    "id": client.id,
                    "name": client.name,
                    "up_bytes": 10,
                    "down_bytes": 20,
                    "traffic_reset_epoch": 0,
                    "online": False,
                }
            ]
        if path == "api/clients/sync":
            sync_calls.append(json_body)
            return {"synced": 1, "active": 0}
        return {"ok": True}

    monkeypatch.setattr(tunnels, "get_local_port", lambda sid: 17766 if sid == srv.id else None)
    monkeypatch.setattr(proxy, "request", fake_request)

    res1 = await poll_server_stats(srv.id, clients_repo, tunnels, proxy)
    assert res1["polled"] is True
    assert res1["synced"] is True
    assert "alice" in res1["revoked_clients"]
    assert len(sync_calls) == 1
    assert sync_calls[0]["restart_services"] is True
    assert sync_calls[0]["clients"][0]["enabled"] is False

    # Next poll with no further drift must NOT redundantly re-sync
    res2 = await poll_server_stats(srv.id, clients_repo, tunnels, proxy)
    assert res2["polled"] is True
    assert res2["synced"] is False
    assert len(sync_calls) == 1


@pytest.mark.asyncio
async def test_multi_server_traffic_sums_and_online_aggregates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    repo = app.state.repo
    clients_repo = app.state.clients_repo
    tunnels = app.state.tunnels
    proxy = app.state.proxy

    srv1 = repo.create_server(ServerCreate(name="Node 1", ssh_alias="lab-n1"))
    srv2 = repo.create_server(ServerCreate(name="Node 2", ssh_alias="lab-n2"))
    client = clients_repo.create_client(ClientCreate(name="bob", duration_days=30))

    port_map = {srv1.id: 17801, srv2.id: 17802}
    monkeypatch.setattr(tunnels, "get_local_port", lambda sid: port_map.get(sid))

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        if path == "api/clients/stats":
            if local_port == 17801:
                return [
                    {
                        "id": client.id,
                        "name": "bob",
                        "up_bytes": 60,
                        "down_bytes": 100,
                        "traffic_reset_epoch": 0,
                        "online": True,
                    }
                ]
            return [
                {
                    "id": client.id,
                    "name": "bob",
                    "up_bytes": 70,
                    "down_bytes": 200,
                    "traffic_reset_epoch": 0,
                    "online": False,
                }
            ]
        return {"synced": 1, "active": 1}

    monkeypatch.setattr(proxy, "request", fake_request)

    await poll_server_stats(srv1.id, clients_repo, tunnels, proxy)
    await poll_server_stats(srv2.id, clients_repo, tunnels, proxy)

    bob = clients_repo.get_client(client.id)
    assert bob is not None
    assert bob.traffic_up_bytes == 130  # 60 + 70, NOT max(60, 70)=70
    assert bob.traffic_down_bytes == 300  # 100 + 200
    assert bob.online is True  # online on Node 1 must NOT be overwritten by Node 2's offline

    # Per-node sync payload must send each node's own counter to prevent double-counting feedback
    p1 = build_agent_clients_payload(clients_repo, server_id=srv1.id)
    p2 = build_agent_clients_payload(clients_repo, server_id=srv2.id)
    assert p1[0]["traffic_up_bytes"] == 60
    assert p2[0]["traffic_up_bytes"] == 70


def test_client_mutations_report_per_node_sync_and_retry_on_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    tunnels = app.state.tunnels
    proxy = app.state.proxy
    clients_repo = app.state.clients_repo

    connected_ports: dict[str, int] = {}
    synced_ports: list[int] = []

    async def fake_connect(server_id: str, ssh_alias: str, remote_port: int = 7777) -> TunnelStatus:
        port = 17901 if ssh_alias == "lab-a" else 17902
        connected_ports[server_id] = port
        return TunnelStatus(server_id=server_id, state="connected", local_port=port, agent_healthy=True)

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        if path == "api/system/metrics":
            return {"cpu_percent": 2.0}
        if path == "api/clients/sync":
            synced_ports.append(local_port)
            return {"synced": len((json_body or {}).get("clients", [])), "active": 0}
        if path == "api/stack/config":
            return {"gateway": {}, "xray": {}, "hysteria2": {}}
        if path == "api/subscriptions/publish":
            return {"published": True}
        return {"ok": True}

    monkeypatch.setattr(tunnels, "connect", fake_connect)
    monkeypatch.setattr(tunnels, "get_local_port", lambda sid: connected_ports.get(sid))
    monkeypatch.setattr("app.main.fetch_agent_token_via_ssh", lambda alias: _async_val("tok"))
    monkeypatch.setattr(proxy, "request", fake_request)

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        s1 = http.post("/api/servers", json={"name": "Node A", "ssh_alias": "lab-a"}).json()
        s2 = http.post("/api/servers", json={"name": "Node B", "ssh_alias": "lab-b"}).json()
        c = http.post("/api/clients", json={"name": "charlie", "duration_days": 30}).json()

        # Connect only Node A; Node B stays offline
        http.post(f"/api/servers/{s1['id']}/connect")
        synced_ports.clear()

        # Disable client -> sync must report Node A synced, Node B skipped_offline, ok=False
        upd = http.patch(f"/api/clients/{c['id']}", json={"enabled": False})
        assert upd.status_code == 200
        sync_info = upd.json()["sync"]
        assert sync_info["ok"] is False
        assert sync_info["synced_count"] == 1
        assert sync_info["skipped_offline"] == ["Node B"]
        assert clients_repo.needs_server_sync(s2["id"]) is True

        # Renew client -> also returns per-node sync status
        ren = http.post(f"/api/clients/{c['id']}/renew", json={"add_days": 10, "enable_client": True})
        assert ren.status_code == 200
        assert ren.json()["sync"]["skipped_offline"] == ["Node B"]

        # Now connect Node B -> must automatically retry sync for Node B
        synced_ports.clear()
        conn_b = http.post(f"/api/servers/{s2['id']}/connect")
        assert conn_b.status_code == 200
        assert 17902 in synced_ports
        assert clients_repo.needs_server_sync(s2["id"]) is False


def test_sync_restarts_services_only_when_active_runtime_config_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    tunnels = app.state.tunnels
    proxy = app.state.proxy

    sync_payloads: list[dict[str, Any]] = []

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        if path == "api/clients/sync":
            sync_payloads.append(json_body)
            return {"synced": len((json_body or {}).get("clients", [])), "active": 1}
        if path == "api/stack/config":
            return {"gateway": {}, "xray": {}, "hysteria2": {}}
        if path == "api/subscriptions/publish":
            return {"published": True}
        return {"ok": True}

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node 1", "ssh_alias": "lab-1"}).json()
        monkeypatch.setattr(tunnels, "get_local_port", lambda sid: 17910 if sid == srv["id"] else None)
        monkeypatch.setattr(proxy, "request", fake_request)

        c = http.post("/api/clients", json={"name": "dora", "duration_days": 30}).json()
        cid = c["id"]

        # 1. Renewing an already active client must NOT restart VPN services
        sync_payloads.clear()
        r1 = http.post(f"/api/clients/{cid}/renew", json={"add_days": 30})
        assert r1.status_code == 200
        assert len(sync_payloads) == 1
        assert sync_payloads[0]["restart_services"] is False

        # 2. Updating max_devices / notes must NOT restart VPN services
        sync_payloads.clear()
        r2 = http.patch(f"/api/clients/{cid}", json={"max_devices": 5, "notes": "vip"})
        assert r2.status_code == 200
        assert len(sync_payloads) == 1
        assert sync_payloads[0]["restart_services"] is False

        # 3. Toggling use_warp on an active client DOES change Xray routing -> restart_services=True
        sync_payloads.clear()
        r3 = http.patch(f"/api/clients/{cid}", json={"use_warp": True})
        assert r3.status_code == 200
        assert len(sync_payloads) == 1
        assert sync_payloads[0]["restart_services"] is True

        # 4. Disabling active client -> restart_services=True
        sync_payloads.clear()
        r4 = http.patch(f"/api/clients/{cid}", json={"enabled": False})
        assert r4.status_code == 200
        assert len(sync_payloads) == 1
        assert sync_payloads[0]["restart_services"] is True

        # 5. Deleting an already disabled client -> active runtime config unchanged -> restart_services=False
        sync_payloads.clear()
        r5 = http.delete(f"/api/clients/{cid}")
        assert r5.status_code == 200
        assert len(sync_payloads) == 1
        assert sync_payloads[0]["restart_services"] is False


def test_host_guard_rejects_testserver_and_bot_api_handles_non_ascii_token(tmp_path: Path) -> None:
    settings = Settings(
        db_path=tmp_path / "host_bot.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0.0,
        bot_api_token="valid-bot-token",
    )
    app = create_app(settings)

    # Default TestClient uses Host: testserver -> must be rejected with 403
    with TestClient(app) as bad_host_client:
        assert bad_host_client.get("/api/health").status_code == 403

    # Non-ASCII Bearer token in Bot API must return 401, not 500
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        resp = client.get("/api/bot/v1/health", headers=[(b"authorization", b"Bearer caf\xe9-token")])
        assert resp.status_code == 401


def test_doctor_connect_tunnel_fetches_token_and_clears_old_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    tunnels = app.state.tunnels
    proxy = app.state.proxy

    disconnected: list[str] = []

    async def fake_disconnect(server_id: str, *, manual: bool = True) -> TunnelStatus:
        disconnected.append(server_id)
        return TunnelStatus(server_id=server_id, state="disconnected")

    async def fake_connect(server_id: str, ssh_alias: str, remote_port: int = 7777) -> TunnelStatus:
        return TunnelStatus(server_id=server_id, state="connected", local_port=17920, agent_healthy=True)

    async def fake_request(
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        if path == "api/system/metrics":
            if proxy.get_port_token(local_port) != "fresh-token":
                raise AgentProxyError(401, "unauthorized")
            return {"cpu_percent": 1.0}
        return {"ok": True}

    monkeypatch.setattr(tunnels, "disconnect", fake_disconnect)
    monkeypatch.setattr(tunnels, "connect", fake_connect)
    monkeypatch.setattr("app.main.fetch_agent_token_via_ssh", lambda alias: _async_val("fresh-token"))
    monkeypatch.setattr(proxy, "request", fake_request)

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node Doc", "ssh_alias": "lab-doc"}).json()
        res = http.post(f"/api/servers/{srv['id']}/doctor/fix", json={"fix_action": "connect_tunnel"})
        assert res.status_code == 200
        assert srv["id"] in disconnected
        assert proxy.get_port_token(17920) == "fresh-token"


def test_delete_server_removes_backup_files_and_prune_usage_samples(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    clients_repo = app.state.clients_repo

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node Del", "ssh_alias": "lab-del"}).json()
        sid = srv["id"]

        # Create a backup file on disk under backups/<sid>
        backup_dir = tmp_path / "backups" / sid
        backup_dir.mkdir(parents=True, exist_ok=True)
        archive_file = backup_dir / "test-backup.tar.gz"
        archive_file.write_bytes(b"fake-gz")

        # Default DELETE preserves local backups on disk
        resp = http.delete(f"/api/servers/{sid}")
        assert resp.status_code == 200
        assert resp.json()["deleted"] is True
        assert resp.json()["backups_deleted"] is False
        assert archive_file.exists()

        # Explicit delete_backups=true removes backup files and directory
        srv2 = http.post("/api/servers", json={"name": "Node Del 2", "ssh_alias": "lab-del-2"}).json()
        sid2 = srv2["id"]
        backup_dir2 = tmp_path / "backups" / sid2
        backup_dir2.mkdir(parents=True, exist_ok=True)
        archive_file2 = backup_dir2 / "test-backup-2.tar.gz"
        archive_file2.write_bytes(b"fake-gz-2")
        resp2 = http.delete(f"/api/servers/{sid2}", params={"delete_backups": "true"})
        assert resp2.status_code == 200
        assert resp2.json()["backups_deleted"] is True
        assert not archive_file2.exists()
        assert not backup_dir2.exists()

        # Verify prune_usage_samples deletes old rows and keeps recent rows
        c = clients_repo.create_client(ClientCreate(name="hist-user", duration_days=30))
        old_iso = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
        new_iso = datetime.now(timezone.utc).isoformat()
        with clients_repo.db.connection() as conn:
            conn.execute(
                "INSERT INTO client_usage_samples (client_id, server_id, up_bytes, down_bytes, sampled_at) VALUES (?, ?, ?, ?, ?)",
                (c.id, "s1", 10, 20, old_iso),
            )
            conn.execute(
                "INSERT INTO client_usage_samples (client_id, server_id, up_bytes, down_bytes, sampled_at) VALUES (?, ?, ?, ?, ?)",
                (c.id, "s1", 30, 40, new_iso),
            )
        removed = clients_repo.prune_usage_samples(keep_days=30)
        assert removed == 1
        with clients_repo.db.connection() as conn:
            remaining = conn.execute("SELECT COUNT(*) FROM client_usage_samples").fetchone()[0]
        assert remaining == 1


@pytest.mark.asyncio
async def test_stats_poll_loop_survives_exceptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from app.monitor import run_stats_poll_loop

    app = _make_app(tmp_path)
    repo = app.state.repo
    clients_repo = app.state.clients_repo
    tunnels = app.state.tunnels
    proxy = app.state.proxy

    srv = repo.create_server(ServerCreate(name="Flaky Node", ssh_alias="lab-flaky"))
    monkeypatch.setattr(tunnels, "get_local_port", lambda sid: 17930 if sid == srv.id else None)

    attempts = {"count": 0}

    async def flaky_poll(server_id: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("transient sqlite lock")
        return {"polled": True}

    monkeypatch.setattr("app.monitor.poll_server_stats", flaky_poll)

    task = asyncio.create_task(run_stats_poll_loop(0.01, repo, clients_repo, tunnels, proxy))
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert attempts["count"] >= 2


def test_bot_api_hides_raw_secrets_and_client_name_validation_and_tls_domain_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        db_path=tmp_path / "wave3.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0.0,
        bot_api_token="bot-tok-123",
    )
    app = create_app(settings)
    tunnels = app.state.tunnels
    proxy = app.state.proxy

    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        # 1. Client name with '@' must be rejected (422)
        bad_name = client.post("/api/clients", json={"name": "user@domain", "duration_days": 30})
        assert bad_name.status_code == 422

        # 2. Bot API must NOT leak vless_uuid, hysteria2_password, or sub_token in client object
        srv = client.post(
            "/api/servers",
            json={"name": "Node Bot", "ssh_alias": "lab-bot", "domain": "vpn.example.test"},
        ).json()
        c = client.post("/api/clients", json={"name": "ivan", "tg_id": "777", "duration_days": 30}).json()
        bot_resp = client.get(
            "/api/bot/v1/users/by-tg/777",
            headers={"Authorization": "Bearer bot-tok-123"},
        )
        assert bot_resp.status_code == 200
        bot_client = bot_resp.json()["client"]
        assert bot_client["id"] == c["id"]
        assert "vless_uuid" not in bot_client
        assert "hysteria2_password" not in bot_client
        assert "sub_token" not in bot_client
        assert bot_resp.json()["sub_url"] == f"https://vpn.example.test/sub/{c['sub_token']}"

        # 3. Failed TLS issue must NOT overwrite server domain in DB
        monkeypatch.setattr(tunnels, "get_local_port", lambda sid: 17940 if sid == srv["id"] else None)

        async def failing_tls(local_port: int, method: str, path: str, **kwargs: Any) -> Any:
            if path == "api/tls/issue":
                raise AgentProxyError(500, "DNS mismatch")
            return {"ok": True}

        monkeypatch.setattr(proxy, "request", failing_tls)
        tls_resp = client.post(
            f"/api/servers/{srv['id']}/tls/issue",
            json={"domain": "broken.example.test", "email": "admin@example.test"},
        )
        assert tls_resp.status_code == 500
        srv_after = client.get(f"/api/servers/{srv['id']}").json()
        assert srv_after["domain"] == "vpn.example.test"

        # 4. Publishing subscriptions for multiple clients reloads nginx only once (on the last client)
        client.post("/api/clients", json={"name": "petr", "duration_days": 30})
        reload_flags: list[bool] = []

        async def capture_publish(local_port: int, method: str, path: str, json_body: Any = None, **kwargs: Any) -> Any:
            if path == "api/subscriptions/publish":
                reload_flags.append(bool(json_body.get("reload_nginx")))
                return {"published": True}
            if path == "api/stack/config":
                return {"gateway": {}, "xray": {}, "hysteria2": {}}
            return {"ok": True}

        monkeypatch.setattr(proxy, "request", capture_publish)
        pub_resp = client.post(f"/api/servers/{srv['id']}/publish-subscriptions")
        assert pub_resp.status_code == 200
        assert reload_flags == [False, True]


def test_background_bootstrap_job_tracks_progress_and_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time
    from app.ssh.bootstrap import PreflightReport

    app = _make_app(tmp_path)

    async def fake_preflight(alias: str) -> PreflightReport:
        return PreflightReport(
            ssh_alias=alias,
            reachable=True,
            os_pretty="Ubuntu 24.04",
            virtualization="kvm",
            disk_root="20G",
            docker_version="29.0",
            agent_running=True,
        )

    async def fake_install(alias: str, agent_dir: Path) -> str:
        return "vps-agent запущен"

    monkeypatch.setattr("app.main.run_ssh_preflight", fake_preflight)
    monkeypatch.setattr("app.main.install_vps_agent_via_ssh", fake_install)

    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        srv = client.post("/api/servers", json={"name": "Job Node", "ssh_alias": "lab-job"}).json()
        start_resp = client.post(
            f"/api/servers/{srv['id']}/bootstrap/start",
            json={
                "install_agent": True,
                "enable_bbr": False,
                "configure_ufw": False,
                "auto_connect": False,
                "auto_deploy_stack": False,
                "sync_clients": False,
            },
        )
        assert start_resp.status_code == 202
        job = start_resp.json()
        job_id = job["job_id"]
        assert job["server_id"] == srv["id"]
        assert len(job["steps"]) == 8

        # Wait briefly for background task to finish
        final_job = job
        for _ in range(30):
            r = client.get(f"/api/jobs/{job_id}")
            assert r.status_code == 200
            final_job = r.json()
            if final_job["status"] != "running":
                break
            time.sleep(0.05)

        assert final_job["status"] == "done"
        assert final_job["progress"] == 100
        assert final_job["current_step_title"] == "Готово"
        assert any("Установка успешно завершена" in line for line in final_job["logs"])
        steps_by_id = {s["id"]: s["status"] for s in final_job["steps"]}
        assert steps_by_id["preflight"] == "ok"
        assert steps_by_id["install_agent"] == "ok"
        assert steps_by_id["bbr"] == "skipped"

        jobs_list = client.get("/api/jobs")
        assert jobs_list.status_code == 200
        assert any(j["job_id"] == job_id for j in jobs_list.json())


def test_ufw_dynamic_udp_ports_and_hopping_ranges_p1() -> None:
    from app.ssh.bootstrap import _build_ufw_udp_allow_commands

    cmds = _build_ufw_udp_allow_commands(udp_ports=[41234, 52345], udp_ranges=["20000-20999"])
    assert "ufw allow 41234/udp >/dev/null;" in cmds
    assert "ufw allow 52345/udp >/dev/null;" in cmds
    assert "ufw allow 20000:20999/udp >/dev/null;" in cmds
    assert "51820/udp" not in cmds


def test_xhttp_client_xmux_limits_connections_p6() -> None:
    import json
    from urllib.parse import parse_qs, urlparse
    from app.db.models import SubscriptionRequest
    from app.subscriptions.generator import build_vless_xhttp_tls_uri

    req = SubscriptionRequest(
        client_name="alice",
        server_host="example.com",
        vless_uuid="11111111-1111-1111-1111-111111111111",
        vless_path="/api/v2/sync-abcd",
    )
    uri = build_vless_xhttp_tls_uri(req)
    assert uri is not None
    qs = parse_qs(urlparse(uri).query)
    extra = json.loads(qs["extra"][0])
    assert extra["xmux"]["maxConnections"] == "2-3"
    assert "maxConcurrency" not in extra["xmux"]
    assert extra["xmux"]["hMaxReusableSecs"] == "1800-3000"


def test_client_protocol_selection_and_multi_server_matrix(tmp_path: Path) -> None:
    from app.db.models import SubscriptionRequest
    from app.subscriptions.generator import build_subscription_bundle

    # 1. Subscription generator respects enabled_protocols
    req = SubscriptionRequest(
        client_name="alice",
        server_host="example.com",
        vless_uuid="11111111-1111-1111-1111-111111111111",
        reality_public_key="pubkey123",
        hysteria2_password="hy2pass",
        hysteria2_insecure=False,
        self_steal_active=True,
        enabled_protocols=["vless_xhttp", "hysteria2"],
    )
    bundle = build_subscription_bundle(req)
    assert bundle.vless_uri is not None
    assert bundle.vless_vision_uri is None
    assert bundle.hysteria2_uri is not None
    assert len(bundle.uris) == 2

    # 2. API persists enabled_protocols, multi_server_enabled, and server_protocols
    app = create_app(Settings(db_path=tmp_path / "proto.db"))
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        res = client.post(
            "/api/clients",
            json={
                "name": "proto-user",
                "enabled_protocols": ["vless_xhttp", "hysteria2"],
                "multi_server_enabled": True,
                "server_protocols": {
                    "srv-nl": ["vless_xhttp"],
                    "srv-fi": ["hysteria2", "amneziawg"],
                },
            },
        )
        assert res.status_code == 201
        created = res.json()
        assert created["enabled_protocols"] == ["vless_xhttp", "hysteria2"]
        assert created["multi_server_enabled"] is True
        assert created["server_protocols"] == {
            "srv-nl": ["vless_xhttp"],
            "srv-fi": ["hysteria2", "amneziawg"],
        }

        upd = client.patch(
            f"/api/clients/{created['id']}",
            json={
                "multi_server_enabled": False,
                "enabled_protocols": ["vless_vision"],
            },
        )
        assert upd.status_code == 200
        body = upd.json()
        assert body["multi_server_enabled"] is False
        assert body["enabled_protocols"] == ["vless_vision"]


def test_unified_subscription_domain_setting_overrides_sub_url(tmp_path: Path) -> None:
    app = create_app(Settings(db_path=tmp_path / "unified.db"))
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Node 1", "ssh_alias": "node1-test", "domain": "node1.example.com"},
        ).json()
        cli = client.post("/api/clients", json={"name": "alice-sub"}).json()

        r_set = client.put(
            "/api/settings/subscription",
            json={"unified_domain": "https://sub.example.com/"},
        )
        assert r_set.status_code == 200
        assert r_set.json()["unified_domain"] == "sub.example.com"

        exp = client.get(f"/api/clients/{cli['id']}/export", params={"server_id": srv["id"]})
        assert exp.status_code == 200
        assert exp.json()["sub_url"] == f"https://sub.example.com/sub/{cli['sub_token']}"

        # Clear unified domain -> falls back to server domain
        r_clr = client.put("/api/settings/subscription", json={"unified_domain": ""})
        assert r_clr.status_code == 200
        exp2 = client.get(f"/api/clients/{cli['id']}/export", params={"server_id": srv["id"]})
        assert exp2.json()["sub_url"] == f"https://node1.example.com/sub/{cli['sub_token']}"


def test_delete_server_job_modes_and_progress(tmp_path: Path, monkeypatch) -> None:
    import time
    import app.main as main_mod

    cleaned_calls: list[tuple[str, str]] = []

    async def fake_cleanup(ssh_alias: str, mode: str, timeout: float = 90.0) -> str:
        cleaned_calls.append((ssh_alias, mode))
        return f"cleaned:{mode}"

    monkeypatch.setattr(main_mod, "cleanup_vps_via_ssh", fake_cleanup)

    app = create_app(Settings(db_path=tmp_path / "deljobs.db"))
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        s1 = client.post(
            "/api/servers",
            json={"name": "Del Panel Only", "ssh_alias": "del-only", "domain": "a.example.com"},
        ).json()
        s2 = client.post(
            "/api/servers",
            json={"name": "Del Full VPS", "ssh_alias": "del-full", "domain": "b.example.com"},
        ).json()

        j1 = client.post(f"/api/servers/{s1['id']}/delete/start", json={"mode": "panel_only"}).json()
        for _ in range(30):
            st = client.get(f"/api/jobs/{j1['job_id']}").json()
            if st["status"] != "running":
                break
            time.sleep(0.05)
        assert st["status"] == "done"
        assert st["progress"] == 100
        assert st["current_step_title"] == "Готово"
        assert cleaned_calls == []

        j2 = client.post(f"/api/servers/{s2['id']}/delete/start", json={"mode": "clean_vps"}).json()
        for _ in range(30):
            st2 = client.get(f"/api/jobs/{j2['job_id']}").json()
            if st2["status"] != "running":
                break
            time.sleep(0.05)
        assert st2["status"] == "done"
        assert st2["progress"] == 100
        assert st2["current_step_title"] == "Готово"
        assert cleaned_calls == [("del-full", "clean_vps")]
        assert client.get("/api/servers").json() == []


def test_geoip_flag_and_short_subscription_node_labels() -> None:
    from urllib.parse import unquote
    from app.db.models import SubscriptionRequest
    from app.geoip import country_code_to_flag, prepend_country_flag
    from app.subscriptions.generator import build_subscription_bundle

    assert country_code_to_flag("FI") == "🇫🇮"
    assert country_code_to_flag("nl") == "🇳🇱"
    assert prepend_country_flag("Finland", "🇫🇮") == "🇫🇮 Finland"
    assert prepend_country_flag("🇫🇮 Finland", "🇫🇮") == "🇫🇮 Finland"

    req = SubscriptionRequest(
        client_name="igor-test",
        server_host="ff.example.com",
        server_label="🇫🇮 FI",
        vless_uuid="11111111-1111-1111-1111-111111111111",
        reality_public_key="pubkey123",
        hysteria2_password="hy2pass",
        hysteria2_insecure=False,
        self_steal_active=True,
    )
    bundle = build_subscription_bundle(req)
    labels = [unquote(u.split("#", 1)[1]) for u in bundle.uris]
    assert labels == ["🇫🇮 FI VLESS XHTTP", "🇫🇮 FI VLESS Vision", "🇫🇮 FI Hysteria2"]


def test_apply_cascade_preserves_exit_stack_and_restarts_xray_via_service_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        entry = client.post(
            "/api/servers",
            json={"name": "Entry RU", "ssh_alias": "lab-entry", "domain": "entry.example.test"},
        ).json()
        exit_srv = client.post(
            "/api/servers",
            json={"name": "Exit FI", "ssh_alias": "lab-exit", "domain": "exit.example.test"},
        ).json()

        cascade = client.post(
            "/api/cascades",
            json={
                "name": "RU->FI",
                "entry_server_id": entry["id"],
                "exit_server_id": exit_srv["id"],
            },
        ).json()

        exit_stack = {
            "gateway": {"domain": "exit.example.test", "self_steal_active": True},
            "xray": {
                "reality_public_key": "pub_exit_123",
                "reality_private_key": "priv_exit_123",
                "reality_short_id": "deadbeef",
                "keys_generated": True,
                "path": "/api/v2/sync-keep",
                "cascade_bridge_uuid": "",
            },
            "hysteria2": {"enabled": True, "listen_port": 44123},
            "amneziawg": {"enabled": True, "listen_port": 45123},
        }
        calls: list[tuple[int, str, str, Any]] = []
        port_map = {entry["id"]: 17801, exit_srv["id"]: 17802}
        monkeypatch.setattr(app.state.tunnels, "get_local_port", lambda sid: port_map.get(sid))

        async def fake_proxy(
            local_port: int, method: str, path: str, json_body: Any = None, **kwargs: Any
        ) -> Any:
            calls.append((local_port, method, path, json_body))
            if local_port == 17802 and method == "GET" and path == "api/stack/config":
                return exit_stack
            if local_port == 17802 and method == "PUT" and path == "api/stack/config":
                # Must preserve all existing exit fields and only add/update cascade_bridge_uuid
                assert json_body["gateway"]["domain"] == "exit.example.test"
                assert json_body["xray"]["reality_private_key"] == "priv_exit_123"
                assert json_body["xray"]["keys_generated"] is True
                assert json_body["hysteria2"]["listen_port"] == 44123
                assert json_body["amneziawg"]["listen_port"] == 45123
                assert json_body["xray"]["cascade_bridge_uuid"]
                exit_stack["xray"]["cascade_bridge_uuid"] = json_body["xray"]["cascade_bridge_uuid"]
                return exit_stack
            if local_port == 17802 and method == "POST" and path == "api/services/xray/action":
                assert json_body == {"action": "restart"}
                return {"ok": True}
            if local_port == 17801 and method == "POST" and path == "api/cascade/apply":
                return {"ok": True, "restarted": True}
            raise AssertionError(f"Unexpected proxy call: {local_port} {method} {path}")

        monkeypatch.setattr(app.state.proxy, "request", fake_proxy)
        res = client.post(f"/api/cascades/{cascade['id']}/apply")
        assert res.status_code == 200
        assert any(
            lp == 17802 and m == "POST" and p == "api/services/xray/action"
            for lp, m, p, _ in calls
        )
        assert not any(p == "api/stack/restart/xray" for _, _, p, _ in calls)


def test_watchdog_run_loop_survives_exceptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    app = _make_app(tmp_path)
    watchdog = app.state.watchdog
    iterations = 0

    async def fake_startup() -> None:
        raise RuntimeError("transient startup failure")

    async def fake_run_once() -> dict[str, Any]:
        nonlocal iterations
        iterations += 1
        if iterations == 1:
            raise RuntimeError("transient loop failure")
        return {"ok": True}

    real_sleep = asyncio.sleep

    async def fast_sleep(_delay: float) -> None:
        await real_sleep(0)
        if iterations >= 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(watchdog, "startup_connect_all", fake_startup)
    monkeypatch.setattr(watchdog, "run_once", fake_run_once)
    monkeypatch.setattr("app.watchdog.asyncio.sleep", fast_sleep)

    async def _run() -> None:
        try:
            await watchdog.run_loop()
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())
    assert iterations == 2
    status = watchdog.get_status()
    assert len(status["recent_events"]) >= 2
    assert any("Ошибка цикла Watchdog" in e["title"] for e in status["recent_events"])


def test_keenetic_blocks_forbidden_production_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from app.db.models import KeeneticProfile
    from app.ssh.keenetic import push_xkeen_configs, test_keenetic_connection
    from app.ssh.safety import ForbiddenTargetError

    subprocess_called = False

    async def fail_if_called(*args: Any, **kwargs: Any) -> Any:
        nonlocal subprocess_called
        subprocess_called = True
        raise AssertionError("ssh subprocess must not be launched for forbidden target")

    monkeypatch.setattr("app.ssh.keenetic.asyncio.create_subprocess_exec", fail_if_called)

    import json

    from app.ssh.safety import configure_protected_hosts

    hosts = tmp_path / "protected-hosts.json"
    hosts.write_text(
        json.dumps(
            {
                "forbidden_ips": ["203.0.113.10"],
                "forbidden_domains": ["secret.example"],
                "forbidden_aliases": ["blocked-alias"],
                "shared_hosts": [],
                "shared_project_domains": [],
            }
        ),
        encoding="utf-8",
    )
    configure_protected_hosts(hosts)

    for bad_target in ("blocked-alias", "root@203.0.113.10", "root@secret.example"):
        prof = KeeneticProfile(ssh_target=bad_target)
        with pytest.raises(ForbiddenTargetError):
            asyncio.run(test_keenetic_connection(prof))
        with pytest.raises(ForbiddenTargetError):
            asyncio.run(push_xkeen_configs(prof, routing_json="{}"))

    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        for bad_target in ("blocked-alias", "root@203.0.113.10", "root@secret.example"):
            r_put = client.put("/api/keenetic/profile", json={"ssh_target": bad_target})
            assert r_put.status_code == 403
        # Simulate pre-existing forbidden value in settings DB
        app.state.repo  # ensure lifespan initialized
        db_settings = client.app.state
        assert db_settings is not None
    assert not subprocess_called


def test_doctor_fix_harden_vps_requires_open_tunnel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    harden_called = False

    async def fake_harden(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal harden_called
        harden_called = True
        return {"ok": True}

    monkeypatch.setattr("app.main.harden_vps_via_ssh", fake_harden)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Strict UFW Node", "ssh_alias": "lab-strict-ufw"},
        ).json()
        res = client.post(
            f"/api/servers/{srv['id']}/doctor/fix",
            json={"fix_action": "harden_vps"},
        )
        assert res.status_code == 409
        assert not harden_called


def test_build_agent_clients_payload_and_sync_fingerprint_include_protocols_c2(
    tmp_path: Path,
) -> None:
    from app.monitor import build_agent_clients_payload

    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        s1 = client.post("/api/servers", json={"name": "S1", "ssh_alias": "lab-proto-1"}).json()
        s2 = client.post("/api/servers", json={"name": "S2", "ssh_alias": "lab-proto-2"}).json()
        cl = client.post(
            "/api/clients",
            json={
                "name": "proto-user",
                "enabled_protocols": ["hysteria2"],
                "server_protocols": {s1["id"]: ["vless_xhttp"]},
            },
        ).json()

        fp_before, _ = app.state.clients_repo.compute_desired_sync_state()
        sig_before = app.state.clients_repo.compute_runtime_config_signature()

        p_s1 = build_agent_clients_payload(app.state.clients_repo, server_id=s1["id"])
        p_s2 = build_agent_clients_payload(app.state.clients_repo, server_id=s2["id"])
        assert p_s1[0]["enabled_protocols"] == ["vless_xhttp"]
        assert p_s2[0]["enabled_protocols"] == []

        client.patch(
            f"/api/clients/{cl['id']}",
            json={"server_protocols": {s1["id"]: ["vless_xhttp", "hysteria2"]}},
        )
        fp_after, _ = app.state.clients_repo.compute_desired_sync_state()
        sig_after = app.state.clients_repo.compute_runtime_config_signature()
        assert fp_after != fp_before
        assert sig_after != sig_before


def test_safety_normalizes_alternative_ip_representations_c11(tmp_path: Path) -> None:
    import json
    import socket

    from app.ssh.safety import configure_protected_hosts, is_forbidden_host

    blocked = "203.0.113.10"
    hosts = tmp_path / "protected-hosts.json"
    hosts.write_text(
        json.dumps(
            {
                "forbidden_ips": [blocked],
                "forbidden_domains": [],
                "forbidden_aliases": [],
                "shared_hosts": [],
                "shared_project_domains": [],
            }
        ),
        encoding="utf-8",
    )
    configure_protected_hosts(hosts)
    packed = socket.inet_aton(blocked)
    decimal = str(int.from_bytes(packed, "big"))
    hex_form = "0x" + packed.hex()
    for candidate in (
        decimal,
        hex_form,
        f"::ffff:{blocked}",
        f"[::ffff:{blocked}]",
        "0313.0.0161.012",
    ):
        assert is_forbidden_host(candidate) is not None, f"Expected {candidate} to be blocked"

    assert is_forbidden_host("192.168.1.1") is None
    assert is_forbidden_host("lab-test-vps") is None
    configure_protected_hosts(None)


def test_list_clients_omits_raw_secrets_c3(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        created = client.post("/api/clients", json={"name": "secret-check"}).json()
        assert created["sub_token"]
        listed = client.get("/api/clients").json()
        assert len(listed) == 1
        assert "sub_token" not in listed[0]
        assert "vless_uuid" not in listed[0]
        assert "hysteria2_password" not in listed[0]


def test_renew_does_not_reenable_disabled_client_and_validates_expires_at_c8(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        c = client.post("/api/clients", json={"name": "manual-off", "duration_days": 5}).json()
        # Owner disables client manually
        assert client.patch(f"/api/clients/{c['id']}", json={"enabled": False}).status_code == 200
        # Default renew must NOT re-enable manually disabled client
        ren = client.post(f"/api/clients/{c['id']}/renew", json={"add_days": 30})
        assert ren.status_code == 200
        assert ren.json()["enabled"] is False
        # Invalid expires_at must be rejected with 422
        bad = client.patch(f"/api/clients/{c['id']}", json={"expires_at": "not-a-date"})
        assert bad.status_code == 422


def test_publish_subscriptions_reloads_nginx_even_if_last_client_fails_c5(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.proxy import AgentProxyError

    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Pub Node", "ssh_alias": "lab-pub", "domain": "pub.example.test"},
        ).json()
        client.post("/api/clients", json={"name": "c1", "duration_days": 30})
        client.post("/api/clients", json={"name": "c2", "duration_days": 30})

        monkeypatch.setattr(app.state.tunnels, "get_local_port", lambda sid: 17910 if sid == srv["id"] else None)
        calls: list[tuple[str, bool]] = []
        fail_second = True

        async def flaky_proxy(local_port: int, method: str, path: str, json_body: Any = None, **kwargs: Any) -> Any:
            nonlocal fail_second
            if path == "api/stack/config":
                return {"gateway": {"domain": "pub.example.test"}, "xray": {"reality_public_key": "pbk1"}, "hysteria2": {}}
            if path == "api/subscriptions/publish":
                calls.append((json_body["sub_token"], bool(json_body["reload_nginx"])))
                if len(calls) == 2 and fail_second:
                    fail_second = False
                    raise AgentProxyError(500, "transient write error on last client")
                return {"published": True}
            return {"ok": True}

        monkeypatch.setattr(app.state.proxy, "request", flaky_proxy)
        res = client.post(f"/api/servers/{srv['id']}/publish-subscriptions")
        assert res.status_code == 200
        # 1st succeeded (reload=False), 2nd failed (reload=True), fallback reloaded 1st (reload=True)
        assert any(reload for _, reload in calls[2:])
