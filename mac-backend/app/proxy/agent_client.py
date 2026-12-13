from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx


def agent_http_client(timeout: float, socket_path: Path | None = None) -> httpx.AsyncClient:
    transport = None
    if socket_path is not None:
        transport = httpx.AsyncHTTPTransport(uds=str(socket_path), trust_env=False)
    return httpx.AsyncClient(timeout=timeout, trust_env=False, transport=transport)


class AgentProxyError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class AgentProxyClient:
    """Forward agent API calls over a local Unix socket or an SSH tunnel."""

    def __init__(
        self,
        timeout: float = 10.0,
        local_agent_socket: Path | None = None,
        local_agent_port: int = 7777,
    ) -> None:
        self.timeout = timeout
        self._local_agent_socket = local_agent_socket
        self._local_agent_port = local_agent_port
        self._tokens_by_port: dict[int, str] = {}

    def set_port_token(self, local_port: int, token: str | None) -> None:
        clean = (token or "").strip()
        if clean:
            self._tokens_by_port[local_port] = clean
        else:
            self._tokens_by_port.pop(local_port, None)

    def clear_port_token(self, local_port: int | None) -> None:
        if local_port is not None:
            self._tokens_by_port.pop(local_port, None)

    def get_port_token(self, local_port: int) -> str | None:
        if self._local_agent_socket is not None and local_port == self._local_agent_port:
            try:
                token = self._local_agent_socket.with_name(".agent_token").read_text(encoding="ascii")
            except (OSError, UnicodeError):
                return None
            return token.strip() or None
        return self._tokens_by_port.get(local_port)

    def _client(self, port: int, timeout: float) -> httpx.AsyncClient:
        socket_path = self._local_agent_socket if port == self._local_agent_port else None
        return agent_http_client(timeout, socket_path)

    async def verify_auth(
        self,
        local_port: int,
        timeout_override: float = 5.0,
    ) -> tuple[bool, str | None]:
        """Verify that requests over this tunnel port pass vps-agent authorization."""
        try:
            await self.request(
                local_port=local_port,
                method="GET",
                path="api/system/metrics",
                timeout_override=timeout_override,
            )
            return True, None
        except AgentProxyError as exc:
            return False, exc.detail or f"Ошибка проверки авторизации агента (HTTP {exc.status_code})"

    def _auth_headers(self, local_port: int, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = dict(extra or {})
        token = self.get_port_token(local_port)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def request(
        self,
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        clean_path = path.lstrip("/")
        url = f"http://127.0.0.1:{local_port}/{clean_path}"
        headers = self._auth_headers(local_port)
        try:
            async with self._client(local_port, timeout_override or self.timeout) as client:
                resp = await client.request(
                    method=method.upper(),
                    url=url,
                    json=json_body,
                    params=params,
                    headers=headers or None,
                )
        except httpx.TimeoutException as exc:
            raise AgentProxyError(504, "Таймаут ответа от vps-agent через SSH-туннель") from exc
        except httpx.HTTPError as exc:
            raise AgentProxyError(
                502,
                f"vps-agent недоступен на локальном порту туннеля {local_port}: {exc}",
            ) from exc

        if resp.status_code >= 400:
            try:
                payload = resp.json()
                detail = payload.get("detail", str(payload))
            except Exception:
                detail = resp.text or f"Ошибка агента HTTP {resp.status_code}"
            raise AgentProxyError(resp.status_code, str(detail))

        if not resp.content:
            return {"ok": True}
        return resp.json()

    async def download_bytes(
        self,
        local_port: int,
        path: str,
        timeout_override: float = 60.0,
    ) -> bytes:
        clean_path = path.lstrip("/")
        url = f"http://127.0.0.1:{local_port}/{clean_path}"
        headers = self._auth_headers(local_port)
        try:
            async with self._client(local_port, timeout_override) as client:
                resp = await client.get(url, headers=headers or None)
        except httpx.HTTPError as exc:
            raise AgentProxyError(502, f"Ошибка скачивания с vps-agent: {exc}") from exc
        if resp.status_code >= 400:
            raise AgentProxyError(resp.status_code, resp.text or "Ошибка агента")
        return resp.content

    async def upload_bytes(
        self,
        local_port: int,
        path: str,
        content: bytes,
        timeout_override: float = 60.0,
    ) -> Any:
        clean_path = path.lstrip("/")
        url = f"http://127.0.0.1:{local_port}/{clean_path}"
        headers = self._auth_headers(local_port, {"Content-Type": "application/gzip"})
        try:
            async with self._client(local_port, timeout_override) as client:
                resp = await client.post(
                    url,
                    content=content,
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            raise AgentProxyError(502, f"Ошибка загрузки в vps-agent: {exc}") from exc
        if resp.status_code >= 400:
            raise AgentProxyError(resp.status_code, resp.text or "Ошибка агента")
        return resp.json()
