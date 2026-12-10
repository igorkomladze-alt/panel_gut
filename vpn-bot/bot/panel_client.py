from __future__ import annotations

from typing import Any

import httpx


class PanelApiError(RuntimeError):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"Panel API {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class PanelApiClient:
    """Async HTTP client for GutPanel local Bot API (/api/bot/v1)."""

    def __init__(
        self,
        base_url: str,
        api_token: str,
        timeout: float = 15.0,
        apply_timeout: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        # For calls that make the panel re-apply clients on the nodes (create, renew, update, delete).
        self.apply_timeout = apply_timeout
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {api_token}"},
            timeout=timeout,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        # An explicit timeout=None would disable the timeout in httpx rather than fall back to the
        # client's one.
        effective_timeout = httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
        resp = await self._client.request(
            method, path, params=params, json=json, timeout=effective_timeout
        )
        if resp.status_code >= 400:
            detail = resp.text
            try:
                body = resp.json()
                if isinstance(body, dict) and "detail" in body:
                    detail = str(body["detail"])
            except Exception:
                pass
            raise PanelApiError(resp.status_code, detail)
        return resp.json()

    async def _apply(self, method: str, path: str, *, json: dict[str, Any] | None = None) -> Any:
        """Send a request after which the panel applies the change on every node before answering."""
        return await self._request(method, path, json=json, timeout=self.apply_timeout)

    async def health(self) -> dict[str, Any]:
        return await self._request("GET", "/health")

    async def get_user_by_tg(self, tg_id: int | str) -> dict[str, Any] | None:
        try:
            return await self._request("GET", f"/users/by-tg/{tg_id}")
        except PanelApiError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def get_user_servers_by_tg(self, tg_id: int | str) -> list[dict[str, Any]]:
        try:
            return await self._request("GET", f"/users/by-tg/{tg_id}/servers")
        except PanelApiError as exc:
            if exc.status_code == 404:
                return []
            raise

    async def list_users(self, query: str = "") -> list[dict[str, Any]]:
        params = {"q": query} if query.strip() else None
        return await self._request("GET", "/users", params=params)

    async def create_user(
        self,
        *,
        name: str,
        tg_id: str | None = None,
        duration_days: int = 30,
        traffic_limit_gb: int = 0,
        max_devices: int = 0,
        enabled_protocols: list[str] | None = None,
        payment_note: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": name,
            "tg_id": tg_id,
            "duration_days": duration_days,
            "traffic_limit_gb": traffic_limit_gb,
            "max_devices": max_devices,
            "payment_note": payment_note,
            "notes": notes,
        }
        if enabled_protocols is not None:
            payload["enabled_protocols"] = list(enabled_protocols)
        return await self._apply("POST", "/users", json=payload)

    async def renew_user(
        self,
        client_id: str,
        *,
        add_days: int | None = 30,
        set_unlimited_time: bool = False,
        reset_traffic: bool = False,
        traffic_limit_gb: int | None = None,
        payment_note: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "add_days": add_days,
            "set_unlimited_time": set_unlimited_time,
            "reset_traffic": reset_traffic,
            "enable_client": False,
            "payment_note": payment_note,
        }
        if traffic_limit_gb is not None:
            payload["traffic_limit_gb"] = traffic_limit_gb
        return await self._apply("POST", f"/users/{client_id}/renew", json=payload)

    async def list_expiring(self, within_days: int = 3) -> list[dict[str, Any]]:
        return await self._request(
            "GET",
            "/users/expiring",
            params={"within_days": within_days},
        )

    async def get_user(self, client_id: str) -> dict[str, Any] | None:
        try:
            return await self._request("GET", f"/users/{client_id}")
        except PanelApiError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def update_user(
        self,
        client_id: str,
        **fields: Any,
    ) -> dict[str, Any]:
        return await self._apply("PATCH", f"/users/{client_id}", json=fields)

    async def delete_user(self, client_id: str) -> dict[str, Any]:
        return await self._apply("DELETE", f"/users/{client_id}")
