from __future__ import annotations

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.ssh.tunnel import LOCAL_AGENT_ALIAS, SSHTunnelManager


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/health":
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
    import threading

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
