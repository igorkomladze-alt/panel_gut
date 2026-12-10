"""SOCKS settings in the process environment must not crash the panel client."""

from __future__ import annotations

import httpx
import pytest

from bot.panel_client import PanelApiClient


@pytest.mark.asyncio
async def test_socks_proxy_from_environment_does_not_crash(monkeypatch) -> None:
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:1")
    monkeypatch.setenv("all_proxy", "socks5://127.0.0.1:1")
    client = PanelApiClient("http://127.0.0.1:9/api/bot/v1", "token", timeout=0.5)
    try:
        await client.health()
    except ImportError as exc:
        raise AssertionError(f"SOCKS from the environment crashed the client: {exc}") from exc
    except (httpx.HTTPError, OSError):
        return
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_panel_client_without_proxy_still_uses_its_transport(monkeypatch) -> None:
    for name in ("ALL_PROXY", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/bot/v1/health"
        return httpx.Response(200, json={"status": "ok"})

    client = PanelApiClient(
        "http://127.0.0.1:8797/api/bot/v1",
        "token",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await client.health() == {"status": "ok"}
    finally:
        await client.close()
