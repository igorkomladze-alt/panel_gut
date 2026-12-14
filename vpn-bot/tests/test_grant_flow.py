from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from aiogram.exceptions import TelegramBadRequest

from bot.config import BotSettings
from bot.handlers import create_router, settle_grant_tasks
from bot.keyboards import (
    DEFAULT_GRANT_MASK,
    admin_access_request_kb,
    admin_grant_protocols_kb,
    mask_to_protocols,
)
from bot.panel_client import PanelApiError
from bot.texts import build_tg_client_name


def _find_callback_handler(router, prefix: str):
    for h in router.callback_query.handlers:
        # Match by handler function name for direct deterministic invocation
        if prefix == "adm:gp:" and h.callback.__name__ == "cb_admin_grant_pick_protocols":
            return h.callback
        if prefix == "adm:gc:" and h.callback.__name__ == "cb_admin_grant_confirm":
            return h.callback
    raise AssertionError(f"Handler for {prefix} not found")


async def _press(handler, call, bot) -> None:
    await handler(call, bot)
    await settle_grant_tasks()


def _make_call(data: str, *, from_id: int = 111) -> SimpleNamespace:
    msg = SimpleNamespace(
        edit_text=AsyncMock(),
        answer_photo=AsyncMock(),
    )
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=from_id, username="admin", full_name="Admin"),
        message=msg,
        answer=AsyncMock(),
    )


def test_grant_protocol_keyboards_and_mask() -> None:
    assert mask_to_protocols(DEFAULT_GRANT_MASK) == ["vless_xhttp", "vless_vision", "hysteria2"]
    assert mask_to_protocols(1 | 4) == ["vless_xhttp", "hysteria2"]
    assert mask_to_protocols(0) == []

    for kb in (
        admin_access_request_kb(6329604845),
        admin_grant_protocols_kb(6329604845, 30, 5),
    ):
        for row in kb.inline_keyboard:
            for btn in row:
                assert btn.callback_data is not None
                assert len(btn.callback_data.encode("utf-8")) <= 64


@pytest.mark.asyncio
async def test_grant_confirm_success_sends_qr_link_and_protocol_specific_guide() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(
            return_value={
                "client": {
                    "id": "c1",
                    "name": "tg-6329604845",
                    "enabled_protocols": ["vless_xhttp", "hysteria2"],
                },
                "sub_url": "https://ru.example.test/sub/tok123",
                "sync_confirmed": True,
                "synced_servers": 2,
                "sync_errors": [],
            }
        )
    )
    router = create_router(settings, panel)  # type: ignore[arg-type]
    handler = _find_callback_handler(router, "adm:gc:")

    bot = SimpleNamespace(
        send_message=AsyncMock(),
        send_photo=AsyncMock(),
    )
    # mask=5 -> vless_xhttp (1) + hysteria2 (4)
    call = _make_call("adm:gc:6329604845:30:5", from_id=111)
    await _press(handler, call, bot)
    assert call.answer.await_args.args[0] == "Принято"
    assert call.message.edit_text.call_args_list[0].args[0] == "Принято"

    panel.create_user.assert_awaited_once()
    _, kwargs = panel.create_user.call_args
    assert kwargs["enabled_protocols"] == ["vless_xhttp", "hysteria2"]
    assert kwargs["duration_days"] == 30

    # User received "Доступ открыт", link, guide (with HY2 note, without AWG) and QR photo
    bot.send_message.assert_awaited_once()
    user_args, _ = bot.send_message.call_args
    assert user_args[0] == 6329604845
    assert "Доступ открыт" in user_args[1]
    assert "https://ru.example.test/sub/tok123" in user_args[1]
    assert "Hysteria2" in user_args[1]
    assert "UDP/QUIC" in user_args[1]
    assert "AmneziaWG" not in user_args[1]

    bot.send_photo.assert_awaited_once()
    photo_args, _ = bot.send_photo.call_args
    assert photo_args[0] == 6329604845

    # Admin sees confirmed success in final edit_text
    final_admin_text = call.message.edit_text.call_args_list[-1].args[0]
    assert "Пользователь добавлен и доступ выдан" in final_admin_text
    assert "Применено на серверах: <b>2</b>" in final_admin_text


@pytest.mark.asyncio
async def test_grant_confirm_unconfirmed_sync_does_not_claim_success_or_notify_user() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(
            return_value={
                "client": {
                    "id": "c2",
                    "name": "tg-777",
                    "enabled_protocols": ["vless_xhttp"],
                },
                "sub_url": "https://ru.example.test/sub/tok777",
                "sync_confirmed": False,
                "synced_servers": 0,
                "sync_errors": ["NL: SSH-туннель не подключён"],
            }
        )
    )
    router = create_router(settings, panel)  # type: ignore[arg-type]
    handler = _find_callback_handler(router, "adm:gc:")

    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    call = _make_call("adm:gc:777:30:1", from_id=111)
    await _press(handler, call, bot)

    # User must NOT receive "Доступ открыт" or QR when VPS sync is unconfirmed
    bot.send_message.assert_not_awaited()
    bot.send_photo.assert_not_awaited()

    final_admin_text = call.message.edit_text.call_args_list[-1].args[0]
    assert "не подтверждена" in final_admin_text
    assert "Пользователь добавлен и доступ выдан" not in final_admin_text


@pytest.mark.asyncio
async def test_grant_confirm_api_error_shows_failure_and_keeps_retry_keyboard() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(side_effect=PanelApiError(409, "Клиент уже существует"))
    )
    router = create_router(settings, panel)  # type: ignore[arg-type]
    handler = _find_callback_handler(router, "adm:gc:")

    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    call = _make_call("adm:gc:888:30:1", from_id=111)
    await _press(handler, call, bot)

    bot.send_message.assert_not_awaited()
    bot.send_photo.assert_not_awaited()
    final_call = call.message.edit_text.call_args_list[-1]
    assert "Не удалось выдать доступ" in final_call.args[0]
    assert "Клиент уже существует" in final_call.args[0]
    assert final_call.kwargs.get("reply_markup") is not None


def test_build_tg_client_name_prefers_username_then_transliterated_full_name() -> None:
    assert build_tg_client_name(12345, username="@Ivan_Petrov", first_name="Иван") == "ivan_petrov"
    assert build_tg_client_name(12345, username=None, first_name="Иван", last_name="Щукин") == "ivan-shchukin"
    assert build_tg_client_name(12345, username="", first_name="Алексей", last_name="Ёлкин") == "aleksey-elkin"
    assert build_tg_client_name(12345, username=None, first_name="🔥🚀") == "tg-12345"


@pytest.mark.asyncio
async def test_grant_confirm_uses_get_chat_transliterated_name_when_not_cached() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(
            return_value={
                "client": {
                    "id": "c9",
                    "name": "ivan-petrov",
                    "enabled_protocols": ["vless_xhttp"],
                },
                "sub_url": "https://ru.example.test/sub/tok9",
                "sync_confirmed": True,
                "synced_servers": 2,
                "sync_errors": [],
            }
        )
    )
    router = create_router(settings, panel)  # type: ignore[arg-type]
    handler = _find_callback_handler(router, "adm:gc:")

    bot = SimpleNamespace(
        get_chat=AsyncMock(return_value=SimpleNamespace(username=None, first_name="Иван", last_name="Петров")),
        send_message=AsyncMock(),
        send_photo=AsyncMock(),
    )
    call = _make_call("adm:gc:6329604845:30:1", from_id=111)
    await _press(handler, call, bot)

    _, kwargs = panel.create_user.call_args
    assert kwargs["name"] == "ivan-petrov"
    assert "Иван Петров" in kwargs["payment_note"]
    assert "Иван Петров" in kwargs["notes"]


@pytest.mark.asyncio
async def test_grant_confirm_saves_at_username_in_payment_note_and_notes() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(
            return_value={
                "client": {
                    "id": "c10",
                    "name": "dmitry_k",
                    "enabled_protocols": ["vless_xhttp"],
                },
                "sub_url": "https://ru.example.test/sub/tok10",
                "sync_confirmed": True,
                "synced_servers": 2,
                "sync_errors": [],
            }
        )
    )
    router = create_router(settings, panel)  # type: ignore[arg-type]
    handler = _find_callback_handler(router, "adm:gc:")

    bot = SimpleNamespace(
        get_chat=AsyncMock(
            return_value=SimpleNamespace(username="dmitry_k", first_name="Дмитрий", last_name="К.")
        ),
        send_message=AsyncMock(),
        send_photo=AsyncMock(),
    )
    call = _make_call("adm:gc:6329604845:30:1", from_id=111)
    await _press(handler, call, bot)

    _, kwargs = panel.create_user.call_args
    assert kwargs["name"] == "dmitry_k"
    assert "@dmitry_k" in kwargs["payment_note"]
    assert "@dmitry_k" in kwargs["notes"]
    assert "Дмитрий К." in kwargs["notes"]



@pytest.mark.asyncio
async def test_grant_confirm_answers_before_the_panel_finishes_and_sends_qr_only_after_sync() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_create(**_kwargs):
        started.set()
        await release.wait()
        return {
            "client": {"id": "c1", "name": "tg-1", "enabled_protocols": ["vless_xhttp"]},
            "sub_url": "https://ru.example.test/sub/tok",
            "sync_confirmed": True,
            "synced_servers": 1,
            "sync_errors": [],
        }

    panel = SimpleNamespace(create_user=slow_create)
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]
    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    call = _make_call("adm:gc:1:30:1", from_id=111)

    running = asyncio.create_task(handler(call, bot))
    await asyncio.wait_for(started.wait(), timeout=2)
    assert call.answer.await_args.args[0] == "Принято"
    assert call.message.edit_text.call_args_list[0].args[0] == "Принято"
    bot.send_message.assert_not_awaited()
    bot.send_photo.assert_not_awaited()

    duplicate = _make_call("adm:gc:1:30:1", from_id=111)
    await handler(duplicate, bot)
    release.set()
    await running
    assert "уже" in duplicate.answer.await_args.args[0]
    await settle_grant_tasks()
    bot.send_message.assert_awaited_once()
    bot.send_photo.assert_awaited_once()


# --- a grant that outlives the bot's patience must not be reported as a failure ---

_TIMEOUT_REPLY = {
    "client": {"id": "c-t1", "name": "tg-555", "enabled_protocols": ["vless_xhttp"]},
    "sub_url": "https://ru.example.test/sub/tok555",
}


@pytest.mark.asyncio
async def test_grant_waits_for_the_panel_longer_than_the_old_15_seconds() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(return_value={**_TIMEOUT_REPLY, "sync_confirmed": True, "synced_servers": 2}),
    )
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]

    call = _make_call("adm:gc:555:30:1", from_id=111)
    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    await _press(handler, call, bot)

    assert settings.apply_timeout_seconds > 15


@pytest.mark.asyncio
async def test_grant_timeout_after_the_panel_created_the_client_is_not_reported_as_a_failure() -> None:
    # httpx timeouts carry an empty message: this is the empty "Ошибка связи с панелью:" admins saw.
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(side_effect=httpx.ReadTimeout("")),
        get_user_by_tg=AsyncMock(return_value=_TIMEOUT_REPLY),
    )
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]

    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    call = _make_call("adm:gc:555:90:5", from_id=111)
    await _press(handler, call, bot)

    # Whether the nodes applied the grant is unknown, so the user is not told it is ready.
    bot.send_message.assert_not_awaited()
    bot.send_photo.assert_not_awaited()

    final_call = call.message.edit_text.call_args_list[-1]
    text = final_call.args[0]
    assert "Доступ, возможно, уже выдан" in text
    assert "не успела ответить за 90 с" in text
    assert "«<code>tg-555</code>»" in text
    assert "Моя подписка / QR" in text
    assert "Не удалось выдать доступ" not in text
    assert final_call.kwargs.get("reply_markup") is not None


@pytest.mark.asyncio
async def test_grant_lost_connection_with_an_existing_client_points_to_the_panel() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(side_effect=httpx.ConnectError("connection reset")),
        get_user_by_tg=AsyncMock(return_value=_TIMEOUT_REPLY),
    )
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]

    call = _make_call("adm:gc:555:30:1", from_id=111)
    await _press(handler, call, SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock()))

    text = call.message.edit_text.call_args_list[-1].args[0]
    assert "Связь с панелью прервалась" in text
    assert "connection reset" in text
    assert "«<code>tg-555</code>»" in text


@pytest.mark.asyncio
async def test_grant_timeout_without_a_client_names_the_error_instead_of_showing_an_empty_one() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(side_effect=httpx.ReadTimeout("")),
        get_user_by_tg=AsyncMock(return_value=None),
    )
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]

    call = _make_call("adm:gc:555:30:1", from_id=111)
    await _press(handler, call, SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock()))

    final_call = call.message.edit_text.call_args_list[-1]
    text = final_call.args[0]
    assert "Не удалось выдать доступ" in text
    assert "не успела ответить за 90 с" in text
    # The empty message of the timeout must not reach the admin as an empty code block.
    assert "<code></code>" not in text
    assert "Клиента в панели нет" in text
    assert final_call.kwargs.get("reply_markup") is not None


@pytest.mark.asyncio
async def test_grant_failure_when_the_panel_cannot_even_be_asked_says_so() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(side_effect=httpx.ReadTimeout("")),
        get_user_by_tg=AsyncMock(side_effect=PanelApiError(503, "Bot API отключён")),
    )
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]

    call = _make_call("adm:gc:555:30:1", from_id=111)
    await _press(handler, call, SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock()))

    text = call.message.edit_text.call_args_list[-1].args[0]
    assert "Не удалось проверить, создан ли клиент" in text
    assert "Клиента в панели нет" not in text


@pytest.mark.asyncio
async def test_grant_result_is_delivered_even_if_telegram_dropped_the_callback_query() -> None:
    settings = BotSettings(admin_tg_ids="111", brand_name="GutVPN")
    panel = SimpleNamespace(
        create_user=AsyncMock(
            return_value={
                "client": {"id": "c-t2", "name": "tg-556", "enabled_protocols": ["vless_xhttp"]},
                "sub_url": "https://ru.example.test/sub/tok556",
                "sync_confirmed": True,
                "synced_servers": 1,
            }
        ),
    )
    handler = _find_callback_handler(create_router(settings, panel), "adm:gc:")  # type: ignore[arg-type]

    call = _make_call("adm:gc:556:30:1", from_id=111)
    call.answer = AsyncMock(
        side_effect=TelegramBadRequest(
            method=object(),  # type: ignore[arg-type]
            message="Bad Request: query is too old and response timeout expired or query id is invalid",
        )
    )
    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    await _press(handler, call, bot)

    bot.send_message.assert_awaited_once()
    assert "Пользователь добавлен и доступ выдан" in call.message.edit_text.call_args_list[-1].args[0]
