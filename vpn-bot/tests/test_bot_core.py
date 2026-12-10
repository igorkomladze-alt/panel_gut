from __future__ import annotations

import json

import httpx
import pytest

from bot.config import BotSettings
from bot.keyboards import admin_client_card_kb, admin_clients_list_kb
from bot.main import build_panel_client
from bot.panel_client import PanelApiClient, PanelApiError
from bot.texts import format_bytes, make_qr_png, render_admin_client_card, render_profile_text


def test_parsed_admin_ids() -> None:
    s = BotSettings(admin_tg_ids="111, 222; 333, invalid")
    assert s.parsed_admin_ids() == {111, 222, 333}


def test_format_and_profile_text() -> None:
    assert format_bytes(0) == "0 Б"
    assert format_bytes(1024 * 1024 * 5) == "5.0 МБ"
    text = render_profile_text(
        "GutVPN",
        {
            "client": {
                "name": "igor-phone",
                "status": "active",
                "online": True,
                "expires_at": "2027-01-01T00:00:00Z",
                "days_left": 25,
                "traffic_total_bytes": 2 * 1024**3,
                "traffic_limit_bytes": 50 * 1024**3,
                "max_devices": 3,
            },
            "sub_url": "https://example.org/sub/tok",
        },
    )
    assert "igor-phone" in text
    assert "25 дн." in text
    assert "до 3" in text


def test_make_qr_png_returns_valid_png_signature() -> None:
    data = make_qr_png("https://example.org/sub/demo123")
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) > 200


def test_admin_card_and_callback_data_within_telegram_limit() -> None:
    sample = {
        "client": {
            "id": "123e4567-e89b-12d3-a456-426614174000",
            "name": "igor-keenetic",
            "status": "active",
            "enabled": True,
            "use_warp": False,
            "online": False,
            "expires_at": "2027-01-01T00:00:00Z",
            "days_left": 29,
            "traffic_total_bytes": 23 * 1024 * 1024,
            "traffic_up_bytes": 1400000,
            "traffic_down_bytes": 22 * 1024 * 1024,
            "traffic_limit_bytes": 0,
            "max_devices": 5,
            "tg_id": "111357649",
            "payment_note": "keenetic",
        },
        "sub_url": "https://ru.example.org/sub/abc123",
    }
    card_text = render_admin_client_card(sample)
    assert "igor-keenetic" in card_text
    assert "<blockquote>" in card_text
    assert "29 дн." in card_text

    list_kb = admin_clients_list_kb([sample], page=0)
    card_kb = admin_client_card_kb(sample, back_page=0)
    for kb in (list_kb, card_kb):
        for row in kb.inline_keyboard:
            for btn in row:
                assert btn.callback_data is not None
                assert len(btn.callback_data.encode("utf-8")) <= 64


@pytest.mark.asyncio
async def test_panel_api_client_requests() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test_tok"
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok", "clients_total": 2})
        if request.url.path.endswith("/users/by-tg/999"):
            return httpx.Response(404, json={"detail": "Not found"})
        if request.url.path.endswith("/users"):
            return httpx.Response(
                200,
                json=[{"client": {"id": "c1", "name": "alice"}, "sub_url": None}],
            )
        return httpx.Response(400, json={"detail": "bad"})

    client = PanelApiClient(
        "http://127.0.0.1:8797/api/bot/v1",
        "test_tok",
        transport=httpx.MockTransport(handler),
    )
    try:
        health = await client.health()
        assert health["clients_total"] == 2
        assert await client.get_user_by_tg(999) is None
        users = await client.list_users()
        assert len(users) == 1
        assert users[0]["client"]["name"] == "alice"
        with pytest.raises(PanelApiError) as exc:
            await client.list_expiring()
        assert exc.value.status_code == 400
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_panel_client_takes_the_apply_timeout_from_settings() -> None:
    client = build_panel_client(BotSettings(apply_timeout_seconds=120))
    try:
        assert client.apply_timeout == 120
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_client_changes_wait_longer_than_reads() -> None:
    timeouts: dict[tuple[str, str], object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts[(request.method, request.url.path)] = request.extensions.get("timeout")
        return httpx.Response(201, json={"client": {"id": "c1", "name": "alice"}})

    client = PanelApiClient(
        "http://127.0.0.1:8797/api/bot/v1",
        "test_tok",
        apply_timeout=90.0,
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.create_user(name="alice")
        await client.renew_user("c1", add_days=30)
        await client.update_user("c1", notes="paid")
        await client.delete_user("c1")
        await client.get_user_by_tg(1)
    finally:
        await client.close()

    base = "/api/bot/v1"
    assert {key: value["read"] for key, value in timeouts.items()} == {
        ("POST", f"{base}/users"): 90.0,
        ("POST", f"{base}/users/c1/renew"): 90.0,
        ("PATCH", f"{base}/users/c1"): 90.0,
        ("DELETE", f"{base}/users/c1"): 90.0,
        ("GET", f"{base}/users/by-tg/1"): 15.0,
    }
