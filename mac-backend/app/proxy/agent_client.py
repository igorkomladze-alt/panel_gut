from __future__ import annotations

from typing import Any

import httpx


class AgentProxyError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class AgentProxyClient:
    """Forwards Control Plane API calls into a remote vps-agent over localhost SSH tunnel."""

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout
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
        return self._tokens_by_port.get(local_port)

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
        token = self._tokens_by_port.get(local_port)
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
            async with httpx.AsyncClient(
                timeout=timeout_override or self.timeout,
                trust_env=False,
            ) as client:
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
            async with httpx.AsyncClient(timeout=timeout_override, trust_env=False) as client:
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
            async with httpx.AsyncClient(timeout=timeout_override, trust_env=False) as client:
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
