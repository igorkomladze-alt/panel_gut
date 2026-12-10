from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

_ALLOWED_PREFIX = "/api/bot/v1/"
_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_FORWARDED_REQ_HEADERS = ("authorization", "content-type", "accept", "user-agent")
_MAX_BODY_BYTES = 2 * 1024 * 1024
# The bot waits apply_timeout_seconds (90) for a grant. This proxy is the VPS
# path to the panel and must not return 502 before the bot itself gives up.
_UPSTREAM_TIMEOUT_SECONDS = 120.0


def is_allowed_bot_api_path(raw_target: str) -> bool:
    """Return True strictly for normalized paths under /api/bot/v1/."""
    if not raw_target or raw_target[0] != "/":
        return False
    if "\\" in raw_target or "\x00" in raw_target:
        return False
    parsed = urlsplit(raw_target)
    if parsed.scheme or parsed.netloc:
        return False
    path = parsed.path
    decoded = unquote(path)
    if "\\" in decoded or "\x00" in decoded:
        return False
    if "//" in path or "//" in decoded:
        return False
    segments = [seg for seg in decoded.split("/") if seg]
    if any(seg in (".", "..") for seg in segments):
        return False
    return path.startswith(_ALLOWED_PREFIX) and decoded.startswith(_ALLOWED_PREFIX)


class BotApiLoopbackProxy:
    """Narrow local HTTP reverse proxy exposing ONLY /api/bot/v1/ to the VPS reverse SSH tunnel."""

    def __init__(self, target_host: str, target_port: int) -> None:
        self.target_host = target_host
        self.target_port = target_port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None

    @property
    def port(self) -> int | None:
        return self._port

    def start(self) -> int:
        if self._server is not None and self._port is not None:
            return self._port

        target_base = f"http://{self.target_host}:{self.target_port}"

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _handle(self) -> None:
                method = self.command.upper()
                if method not in _ALLOWED_METHODS:
                    self._send_json(405, {"detail": f"Метод {method} не разрешён."})
                    return
                if not is_allowed_bot_api_path(self.path):
                    self._send_json(
                        403,
                        {"detail": "Обратный туннель бота разрешает доступ только к /api/bot/v1/."},
                    )
                    return

                content_length = int(self.headers.get("Content-Length") or "0")
                if content_length < 0 or content_length > _MAX_BODY_BYTES:
                    self._send_json(413, {"detail": "Слишком большой размер запроса."})
                    return
                body = self.rfile.read(content_length) if content_length > 0 else b""

                fwd_headers: dict[str, str] = {}
                for hdr in _FORWARDED_REQ_HEADERS:
                    val = self.headers.get(hdr)
                    if val is not None:
                        fwd_headers[hdr] = val

                try:
                    with httpx.Client(trust_env=False, timeout=_UPSTREAM_TIMEOUT_SECONDS) as client:
                        resp = client.request(
                            method,
                            f"{target_base}{self.path}",
                            headers=fwd_headers,
                            content=body if body else None,
                        )
                except httpx.HTTPError as exc:
                    self._send_json(502, {"detail": f"Ошибка связи с Bot API панели: {exc}"})
                    return

                resp_bytes = resp.content
                self.send_response(resp.status_code)
                ctype = resp.headers.get("content-type", "application/json; charset=utf-8")
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(resp_bytes)

            def do_GET(self) -> None:
                self._handle()

            def do_POST(self) -> None:
                self._handle()

            def do_PUT(self) -> None:
                self._handle()

            def do_PATCH(self) -> None:
                self._handle()

            def do_DELETE(self) -> None:
                self._handle()

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        self._server = server
        self._port = int(server.server_address[1])
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="gutpanel-bot-api-proxy",
            daemon=True,
        )
        self._thread.start()
        return self._port

    def stop(self) -> None:
        server = self._server
        self._server = None
        self._port = None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        self._thread = None
