from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import CascadeCreate, ServerCreate, TunnelStatus
from app.fleet import MacProbeResult, _inspect_single_server, collect_fleet_health, probe_server_from_mac
from app.main import create_app
from app.proxy import AgentProxyError
from app.ssh.bootstrap import ServerSecurityStatus


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
        )
    )


def test_sync_does_not_mark_server_synced_when_agent_reports_unapplied(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node S1", "ssh_alias": "lab-s1"}).json()
        http.post("/api/clients", json={"name": "alice", "duration_days": 30})
        assert app.state.clients_repo.needs_server_sync(srv["id"]) is True

        async def fake_request(local_port, method, path, **kwargs):
            if path == "api/clients/sync":
                return {
                    "synced": 1,
                    "active": 1,
                    "saved": True,
                    "applied": False,
                    "services_applied": False,
                    "failed_services": ["xray"],
                }
            return {}

        with (
            patch.object(app.state.tunnels, "get_local_port", return_value=17700),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            res = http.post(f"/api/servers/{srv['id']}/sync-clients")
            assert res.status_code == 502
            assert "xray" in res.json()["detail"]
            # Must still need sync so panel retries
            assert app.state.clients_repo.needs_server_sync(srv["id"]) is True


def test_connect_all_distinguishes_ssh_connected_and_agent_ready(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node Auth", "ssh_alias": "lab-auth"}).json()
        fake_st = TunnelStatus(
            server_id=srv["id"],
            state="connected",
            local_port=17701,
            agent_healthy=True,
        )
        with (
            patch.object(app.state.tunnels, "connect", new=AsyncMock(return_value=fake_st)),
            patch("app.main.fetch_agent_token_via_ssh", new=AsyncMock(return_value=None)),
            patch.object(app.state.proxy, "verify_auth", new=AsyncMock(return_value=(False, "HTTP 401 Unauthorized"))),
        ):
            res = http.post("/api/servers/connect-all")
            assert res.status_code == 200
            body = res.json()
            assert body["ssh_connected"] == 1
            assert body["agent_ready"] == 0
            assert body["ok"] is False
            assert body["results"][0]["ssh_connected"] is True
            assert body["results"][0]["agent_ready"] is False
            assert "401" in (body["results"][0]["error"] or "")


async def test_fleet_probe_not_configured_is_offline_not_fail(tmp_path: Path) -> None:
    probe = await probe_server_from_mac("", "")
    assert probe.status == "not_configured"
    assert probe.tcp_443_ok is False

    app = _make_app(tmp_path)
    srv = app.state.repo.create_server(
        ServerCreate(
            name="NoIP",
            ssh_alias="lab-noip",
        )
    )
    with patch(
        "app.fleet._get_cached_security",
        new=AsyncMock(return_value=ServerSecurityStatus(ssh_alias="lab-noip", reachable=False)),
    ):
        health = await _inspect_single_server(srv, app.state.tunnels, app.state.proxy, force_security=False)
        assert health.overall == "offline"
        assert health.from_mac.status == "not_configured"
        assert not any(i.id == "rf_probe_443" for i in health.issues)


@pytest.mark.parametrize(
    ("snapshot_error", "metrics_error", "doctor_failure", "probe_failure", "overall", "issue_ids"),
    [
        (None, None, False, False, "ok", []),
        (504, None, False, False, "warn", ["agent_diagnostics_incomplete"]),
        (504, 502, False, False, "fail", ["agent_unreachable"]),
        (504, None, False, True, "fail", ["agent_diagnostics_incomplete", "rf_probe_443"]),
        (404, None, False, False, "warn", ["agent_diagnostics_incomplete"]),
        (404, None, True, False, "fail", ["doctor_data_dir", "agent_diagnostics_incomplete"]),
    ],
)
async def test_watchdog_confirms_diagnostics_failure_with_metrics(
    tmp_path: Path,
    snapshot_error: int | None,
    metrics_error: int | None,
    doctor_failure: bool,
    probe_failure: bool,
    overall: str,
    issue_ids: list[str],
) -> None:
    app = _make_app(tmp_path)
    state = app.state
    srv = state.repo.create_server(ServerCreate(name="Lab", ssh_alias="lab-stats"))
    tunnel = TunnelStatus(server_id=srv.id, state="connected", local_port=17700)
    metrics = {"cpu_percent": 42.0, "memory": {"percent": 23.0}, "disk": {"percent": 11.0}}
    checks = [{"id": "data_dir", "status": "fail", "title": "Data dir"}] if doctor_failure else []
    mac_probe = MacProbeResult(status="fail" if probe_failure else "ok", tcp_443_ok=not probe_failure)
    security = ServerSecurityStatus(ssh_alias=srv.ssh_alias, reachable=False)

    async def agent_request(local_port, method, path, *, timeout_override):
        assert local_port == 17700 and method == "GET"
        if path == "api/snapshot":
            if snapshot_error is not None:
                raise AgentProxyError(snapshot_error, "snapshot failed")
            return {"metrics": metrics, "services": [], "doctor": {"checks": []}, "bbr": {}}
        if path == "api/system/metrics":
            assert timeout_override == (12.0 if snapshot_error == 404 else 5.0)
            if metrics_error is not None:
                raise AgentProxyError(metrics_error, "metrics failed")
            return metrics
        if path == "api/services":
            return []
        if path == "api/doctor":
            return {"checks": checks}
        if path == "api/tools/bbr":
            raise AgentProxyError(504, "BBR timed out")
        raise AssertionError(path)

    with (
        patch.object(state.tunnels, "get_status", new=AsyncMock(return_value=tunnel)),
        patch.object(state.tunnels, "get_local_port", return_value=17700),
        patch.object(state.proxy, "request", side_effect=agent_request) as request,
        patch("app.fleet.probe_server_from_mac", new=AsyncMock(return_value=mac_probe)),
        patch("app.fleet._get_cached_security", new=AsyncMock(return_value=security)),
        patch.object(state.watchdog, "_dispatch_alert", new_callable=AsyncMock) as dispatch,
    ):
        report = await collect_fleet_health(state.repo, state.tunnels, state.proxy)
        alerts = await state.watchdog.evaluate_health_report(report)

    health = report.servers[0]
    assert health.overall == overall
    assert [issue.id for issue in health.issues] == issue_ids
    assert health.cpu_percent == (None if metrics_error is not None else 42.0)
    assert [event.level for event in alerts] == (["fail"] if overall == "fail" else [])
    assert dispatch.await_count == len(alerts)
    if alerts:
        assert alerts[0].detail == next(issue.title for issue in health.issues if issue.severity == "fail")
    paths = [call.args[2] for call in request.await_args_list]
    assert paths[0] == "api/snapshot"
    assert paths.count("api/system/metrics") == (0 if snapshot_error is None else 1)


def test_clear_cascade_cleans_bridge_uuid_on_exit_node(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        s1 = http.post("/api/servers", json={"name": "Entry", "ssh_alias": "lab-e1"}).json()
        s2 = http.post("/api/servers", json={"name": "Exit", "ssh_alias": "lab-e2"}).json()
        cascade = http.post(
            "/api/cascades",
            json={
                "name": "RU-EU",
                "entry_server_id": s1["id"],
                "exit_server_id": s2["id"],
            },
        ).json()

        calls: list[tuple[int, str, str, object]] = []

        async def fake_request(local_port, method, path, json_body=None, **kwargs):
            calls.append((local_port, method, path, json_body))
            return {"ok": True}

        def fake_port(sid: str):
            return 17801 if sid == s1["id"] else 17802

        with (
            patch.object(app.state.tunnels, "get_local_port", side_effect=fake_port),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            res = http.post(f"/api/cascades/{cascade['id']}/clear")
            assert res.status_code == 200
            body = res.json()
            assert body["ok"] is True
            assert s2["id"] in body["cleaned_exit_servers"]
            assert any(
                c[0] == 17802 and c[1] == "PUT" and c[2] == "api/stack/config"
                and c[3] == {"xray": {"cascade_bridge_uuid": ""}}
                for c in calls
            )
            assert any(
                c[0] == 17802 and c[1] == "POST" and c[2] == "api/services/xray/action"
                for c in calls
            )


def test_bot_api_create_user_respects_enabled_protocols_and_reports_sync_confirmation(
    tmp_path: Path,
) -> None:
    app = create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            bot_api_token="test-bot-tok",
            stats_poll_interval_seconds=0.0,
        )
    )
    headers = {"Authorization": "Bearer test-bot-tok"}

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post(
            "/api/servers",
            json={
                "name": "Node Sub",
                "ssh_alias": "lab-sub",
                "host": "203.0.113.55",
                "domain": "sub.example.test",
            },
        ).json()

        # 1) When server tunnel is offline, sync_confirmed must be False
        res_offline = http.post(
            "/api/bot/v1/users",
            headers=headers,
            json={
                "name": "tg-1001",
                "tg_id": "1001",
                "duration_days": 30,
                "enabled_protocols": ["vless_xhttp"],
            },
        )
        assert res_offline.status_code == 201
        body_off = res_offline.json()
        assert body_off["sync_confirmed"] is False
        assert body_off["synced_servers"] == 0
        assert body_off["client"]["enabled_protocols"] == ["vless_xhttp"]

        # 2) When server tunnel is connected and agent confirms sync, sync_confirmed is True
        async def fake_request(local_port, method, path, **kwargs):
            if path == "api/clients/sync":
                return {"synced": 2, "active": 2, "applied": True, "failed_services": []}
            if path == "api/subscriptions/publish":
                return {"published": True, "reloaded": True}
            if path == "api/stack/config":
                return {
                    "gateway": {"domain": "sub.example.test", "self_steal_active": True},
                    "xray": {"reality_public_key": "pub123", "reality_short_id": "abcd"},
                    "hysteria2": {"listen_port": 443, "mode": "salamander_hopping", "salamander_password": "pw"},
                }
            return {}

        with (
            patch.object(app.state.tunnels, "get_local_port", return_value=17705),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            # Exported subscription for tg-1001 must contain ONLY vless_xhttp (no Vision, no Hysteria2)
            exp1 = http.get(f"/api/clients/{body_off['client']['id']}/export").json()
            assert len(exp1["uris"]) == 1
            assert exp1["uris"][0].startswith("vless://")
            assert "type=xhttp" in exp1["uris"][0]
            assert not any(u.startswith("hysteria2://") for u in exp1["uris"])

            res_ok = http.post(
                "/api/bot/v1/users",
                headers=headers,
                json={
                    "name": "tg-1002",
                    "tg_id": "1002",
                    "duration_days": 30,
                    "enabled_protocols": ["vless_xhttp", "hysteria2"],
                },
            )
            assert res_ok.status_code == 201
            body_ok = res_ok.json()
            assert body_ok["sync_confirmed"] is True
            assert body_ok["synced_servers"] == 1
            assert body_ok["client"]["enabled_protocols"] == ["vless_xhttp", "hysteria2"]

            # Exported subscription for tg-1002 must contain ONLY vless_xhttp + hysteria2 (no Vision)
            exp2 = http.get(f"/api/clients/{body_ok['client']['id']}/export").json()
            assert len(exp2["uris"]) == 2
            assert any(u.startswith("vless://") and "type=xhttp" in u for u in exp2["uris"])
            assert any(u.startswith("hysteria2://") for u in exp2["uris"])
            assert not any("flow=xtls-rprx-vision" in u for u in exp2["uris"])

