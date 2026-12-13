from __future__ import annotations

import asyncio
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingUnixStreamServer

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.ssh.tunnel import LOCAL_AGENT_ALIAS, SSHTunnelManager


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/system/metrics" and self.headers.get("Authorization") != "Bearer fixture":
            self.send_response(401)
            self.end_headers()
            return
        if self.path in {"/api/health", "/api/system/metrics"}:
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, fmt: str, *args: object) -> None:
        return


def test_same_host_agent_connects_without_ssh(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)
    port = server.server_address[1]

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    manager = SSHTunnelManager(state_file=tmp_path / "tunnels.json")
    try:
        status = asyncio.run(manager.connect("local", LOCAL_AGENT_ALIAS, remote_port=port))
        assert status.state == "connected"
        assert status.agent_healthy is True
        assert manager.get_local_port("local") == port
        saved = tmp_path / "tunnels.json"
        if saved.exists():
            assert json.loads(saved.read_text(encoding="utf-8")) == []
    finally:
        server.shutdown()
        asyncio.run(manager.close_all())


def test_same_host_agent_stays_unconnected_when_health_fails(tmp_path: Path) -> None:
    manager = SSHTunnelManager(state_file=tmp_path / "tunnels.json")
    status = asyncio.run(manager.connect("local", LOCAL_AGENT_ALIAS, remote_port=1))
    assert status.state == "error"
    assert status.agent_healthy is False
    assert manager.get_local_port("local") is None


def test_linux_panel_connects_and_authenticates_local_agent_over_unix_socket(tmp_path: Path, monkeypatch) -> None:
    async def unexpected_ssh_token(_alias: str) -> str:
        raise AssertionError("Local agent authentication must not use SSH")

    monkeypatch.setattr("app.main.fetch_agent_token_via_ssh", unexpected_ssh_token)
    with tempfile.TemporaryDirectory(prefix="gutpanel-", dir="/tmp") as directory:
        agent_dir = Path(directory)
        (agent_dir / ".agent_token").write_text("fixture\n", encoding="ascii")
        with ThreadingUnixStreamServer(str(agent_dir / "agent.sock"), _Health) as agent:
            worker = threading.Thread(target=agent.serve_forever, daemon=True)
            worker.start()
            try:
                settings = Settings(
                    db_path=tmp_path / "vpspanel.db",
                    local_agent_data_dir=agent_dir,
                    local_agent_port=17700,
                    stats_poll_interval_seconds=0,
                    enable_watchdog=False,
                )
                with TestClient(create_app(settings), base_url="http://127.0.0.1:8797") as panel:
                    created = panel.post(
                        "/api/servers",
                        json={"name": "Local", "ssh_alias": LOCAL_AGENT_ALIAS, "host": "127.0.0.1", "agent_port": 17700},
                    )
                    assert created.status_code == 201
                    status = panel.post(f"/api/servers/{created.json()['id']}/connect").json()
                    assert status["state"] == "connected"
                    assert status["agent_healthy"] is True
                    assert panel.app.state.tunnels._allocate_local_port() != 17700
            finally:
                agent.shutdown()
                worker.join()
