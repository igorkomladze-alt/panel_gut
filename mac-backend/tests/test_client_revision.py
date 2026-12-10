from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import ServerCreate
from app.main import create_app
from app.monitor import sync_clients_to_server
from app.proxy import AgentProxyError


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
        )
    )


def _applied(revision: int) -> dict[str, object]:
    return {
        "applied": True,
        "applied_revision": revision,
        "stale": False,
        "failed_services": [],
        "service_results": {"xray": "skipped"},
        "nginx_reloaded": True,
        "synced": 0,
        "active": 0,
    }


@pytest.mark.asyncio
async def test_one_server_runs_one_client_sync_at_a_time(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    created = app.state.repo.create_server(ServerCreate(name="Node", ssh_alias="node-a"))
    inflight = 0
    max_inflight = 0

    async def fake_request(local_port: int, method: str, path: str, json_body=None, **kwargs):
        nonlocal inflight, max_inflight
        inflight += 1
        max_inflight = max(max_inflight, inflight)
        await asyncio.sleep(0.05)
        inflight -= 1
        return _applied(json_body["revision"])

    with patch.object(app.state.proxy, "request", side_effect=fake_request):
        await asyncio.gather(
            sync_clients_to_server(
                created.id,
                local_port=18001,
                clients_repo=app.state.clients_repo,
                proxy=app.state.proxy,
                restart_services=False,
            ),
            sync_clients_to_server(
                created.id,
                local_port=18001,
                clients_repo=app.state.clients_repo,
                proxy=app.state.proxy,
                restart_services=False,
            ),
        )
    assert max_inflight == 1


def test_deploy_marks_the_revision_only_after_the_stack_starts(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node", "ssh_alias": "node-a"}).json()
        calls: list[str] = []
        mode = {"sync": "unapplied", "deploy": "ok"}

        async def fake_request(local_port: int, method: str, path: str, json_body=None, **kwargs):
            calls.append(path)
            if path == "api/clients/sync":
                assert "revision" in json_body
                if mode["sync"] == "unapplied":
                    return {
                        "applied": False,
                        "applied_revision": 0,
                        "stale": False,
                        "failed_services": ["xray"],
                        "service_results": {"xray": "error:down"},
                        "nginx_reloaded": True,
                    }
                return _applied(json_body["revision"])
            if path == "api/stack/deploy":
                if mode["deploy"] == "fail":
                    raise AgentProxyError(500, "compose failed")
                return {"ok": True}
            raise AssertionError(path)

        with (
            patch.object(app.state.tunnels, "get_local_port", return_value=18080),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            refused = http.post(f"/api/servers/{srv['id']}/deploy")
            assert refused.status_code == 502
            assert calls == ["api/clients/sync"]
            assert app.state.clients_repo.needs_server_sync(srv["id"]) is True

            mode["sync"] = "applied"
            mode["deploy"] = "fail"
            calls.clear()
            failed = http.post(f"/api/servers/{srv['id']}/deploy")
            assert failed.status_code == 500
            assert failed.json()["detail"] == "compose failed"
            assert calls == ["api/clients/sync", "api/stack/deploy"]
            failed_state = app.state.clients_repo.get_server_sync_state(srv["id"])
            assert failed_state is not None
            assert "не отмечены применёнными" in failed_state["last_error"]
            assert app.state.clients_repo.needs_server_sync(srv["id"]) is True

            mode["deploy"] = "ok"
            calls.clear()
            started = http.post(f"/api/servers/{srv['id']}/deploy")
            assert started.status_code == 200, started.text
            state = app.state.clients_repo.get_server_sync_state(srv["id"])
            assert state is not None
            assert state["applied_revision"] >= 1
            assert state["last_error"] == ""
            assert app.state.clients_repo.needs_server_sync(srv["id"]) is False
