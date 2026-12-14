from __future__ import annotations

import asyncio
import html
import logging
import time

import httpx
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message

from bot.config import BotSettings
from bot.keyboards import (
    DEFAULT_GRANT_MASK,
    admin_access_request_kb,
    admin_client_card_kb,
    admin_clients_list_kb,
    admin_delete_confirm_kb,
    admin_expiring_list_kb,
    admin_grant_protocols_kb,
    admin_menu_kb,
    admin_renew_request_kb,
    back_home_kb,
    main_menu_kb,
    mask_to_protocols,
    servers_status_kb,
    subscription_kb,
)
from bot.panel_client import PanelApiClient, PanelApiError
from bot.texts import (
    build_tg_client_name,
    format_protocols_list,
    make_qr_png,
    render_access_granted_text,
    render_admin_client_card,
    render_grant_protocol_picker_text,
    render_guides_text,
    render_no_access_text,
    render_profile_text,
    render_user_servers_text,
)

logger = logging.getLogger("gutpanel.bot")

# Grant delivery outlives the button press: the handler answers Telegram at once and this set
# keeps the follow-up task alive until the panel confirms the nodes.
_pending_grant_tasks: set[asyncio.Task[None]] = set()


def _track_grant_task(task: asyncio.Task[None]) -> None:
    _pending_grant_tasks.add(task)

    def _finished(done: asyncio.Task[None]) -> None:
        _pending_grant_tasks.discard(done)
        if done.cancelled():
            return
        exc = done.exception()
        if exc is not None:
            logger.error("Ошибка фоновой выдачи доступа (%s)", type(exc).__name__)

    task.add_done_callback(_finished)


async def settle_grant_tasks() -> None:
    """Wait until grant deliveries started by the button have finished."""
    while _pending_grant_tasks:
        await asyncio.gather(*tuple(_pending_grant_tasks), return_exceptions=True)


def create_router(settings: BotSettings, panel: PanelApiClient) -> Router:
    router = Router(name="gutpanel_bot")
    admin_ids = settings.parsed_admin_ids()

    def is_admin(user_id: int | None) -> bool:
        return bool(user_id and user_id in admin_ids)

    async def safe_edit(
        call: CallbackQuery,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> bool:
        if not call.message:
            return False
        try:
            await call.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            return True
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return False
            raise

    async def answer_callback(
        call: CallbackQuery,
        text: str | None = None,
        *,
        show_alert: bool = False,
    ) -> None:
        """Answer a callback query unless Telegram has already dropped it as too old.

        A grant waits for every node to apply it, which can outlive the short window Telegram
        gives for answering a query; the admin message itself is edited regardless.
        """
        try:
            await call.answer(text, show_alert=show_alert)
        except TelegramBadRequest as exc:
            if "too old" not in str(exc).lower():
                raise

    async def send_home(target: Message | CallbackQuery, tg_id: int) -> None:
        try:
            bundle = await panel.get_user_by_tg(tg_id)
        except Exception as exc:
            logger.warning("Panel API error on home for tg_id=%s: %s", tg_id, exc)
            text = "⚠️ Панель временно недоступна. Попробуйте через минуту."
            kb = back_home_kb()
        else:
            if bundle:
                text = render_profile_text(settings.brand_name, bundle)
                kb = main_menu_kb(has_access=True, is_admin=is_admin(tg_id))
            else:
                text = render_no_access_text(
                    settings.brand_name, tg_id, settings.support_contact
                )
                kb = main_menu_kb(has_access=False, is_admin=is_admin(tg_id))

        if isinstance(target, Message):
            await target.answer(text, parse_mode="HTML", reply_markup=kb)
        else:
            await safe_edit(target, text, reply_markup=kb)

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        if not message.from_user:
            return
        await send_home(message, message.from_user.id)

    @router.callback_query(F.data.in_({"menu:home", "menu:status"}))
    async def cb_home(call: CallbackQuery) -> None:
        if not call.from_user:
            return
        await send_home(call, call.from_user.id)
        await call.answer()

    @router.callback_query(F.data == "menu:servers")
    async def cb_servers(call: CallbackQuery) -> None:
        if not call.from_user:
            return
        try:
            servers = await panel.get_user_servers_by_tg(call.from_user.id)
        except Exception:
            await call.answer("Панель временно недоступна", show_alert=True)
            return
        changed = await safe_edit(
            call,
            render_user_servers_text(settings.brand_name, servers),
            reply_markup=servers_status_kb(),
        )
        await call.answer("Данные актуальны" if not changed else None)

    @router.callback_query(F.data == "menu:sub")
    async def cb_sub(call: CallbackQuery) -> None:
        if not call.from_user or not call.message:
            return
        try:
            bundle = await panel.get_user_by_tg(call.from_user.id)
        except Exception:
            await call.answer("Панель временно недоступна", show_alert=True)
            return

        if not bundle:
            await call.answer("Подписка не найдена", show_alert=True)
            return

        sub_url = bundle.get("sub_url")
        if sub_url:
            text = (
                f"<b>🔑 Ваша ссылка подписки</b>\n\n"
                f"<code>{html.escape(str(sub_url))}</code>\n\n"
                "Нажмите на ссылку, чтобы скопировать её в Happ или Hiddify, "
                "либо получите QR-код кнопкой ниже."
            )
        else:
            text = (
                "<b>🔑 Подписка пока без домена</b>\n\n"
                "Администратору нужно привязать домен с TLS в GutPanel, чтобы появилась HTTPS-ссылка."
            )

        await call.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=subscription_kb(has_sub_url=bool(sub_url)),
        )
        await call.answer()

    @router.callback_query(F.data == "menu:qr")
    async def cb_qr(call: CallbackQuery) -> None:
        if not call.from_user or not call.message:
            return
        try:
            bundle = await panel.get_user_by_tg(call.from_user.id)
        except Exception:
            await call.answer("Ошибка связи с панелью", show_alert=True)
            return

        sub_url = bundle.get("sub_url") if bundle else None
        if not sub_url:
            await call.answer("Ссылка подписки недоступна", show_alert=True)
            return

        png_bytes = make_qr_png(str(sub_url))
        await call.message.answer_photo(
            BufferedInputFile(png_bytes, filename="subscription-qr.png"),
            caption="Отсканируйте QR-код в приложении Happ или Hiddify.",
        )
        await call.answer()

    @router.callback_query(F.data == "menu:guides")
    async def cb_guides(call: CallbackQuery) -> None:
        if not call.message:
            return
        await call.message.edit_text(
            render_guides_text(settings.brand_name),
            parse_mode="HTML",
            reply_markup=back_home_kb(),
        )
        await call.answer()

    _request_cooldowns: dict[tuple[int, str], float] = {}
    _REQUEST_COOLDOWN_SEC = 300.0
    grants_in_progress: set[int] = set()
    _pending_request_users: dict[int, tuple[str | None, str | None, str | None]] = {}

    def _check_request_cooldown(user_id: int, action: str) -> int:
        now = time.monotonic()
        key = (user_id, action)
        last = _request_cooldowns.get(key)
        if last is not None:
            remaining = _REQUEST_COOLDOWN_SEC - (now - last)
            if remaining > 0:
                return max(1, int(remaining))
        _request_cooldowns[key] = now
        return 0

    @router.callback_query(F.data == "menu:renew")
    async def cb_renew_request(call: CallbackQuery, bot: Bot) -> None:
        if not call.from_user:
            return
        if not admin_ids:
            await call.answer("Администраторы не настроены в боте.", show_alert=True)
            return
        wait_sec = _check_request_cooldown(call.from_user.id, "renew")
        if wait_sec > 0:
            await call.answer(
                f"Заявка уже отправлена. Повторно можно через {wait_sec} сек.",
                show_alert=True,
            )
            return
        try:
            bundle = await panel.get_user_by_tg(call.from_user.id)
        except Exception:
            await call.answer("Ошибка связи с панелью", show_alert=True)
            return
        if not bundle:
            await call.answer("Подписка не найдена", show_alert=True)
            return

        client = bundle["client"]
        _pending_request_users[call.from_user.id] = (
            call.from_user.username,
            call.from_user.first_name,
            call.from_user.last_name,
        )
        user_label = (
            f"@{call.from_user.username}"
            if call.from_user.username
            else html.escape(call.from_user.full_name)
        )
        admin_text = (
            "<b>🔄 Заявка на продление</b>\n\n"
            f"Клиент: <code>{html.escape(str(client['name']))}</code>\n"
            f"Telegram: {user_label} (<code>{call.from_user.id}</code>)\n"
            f"Текущий остаток: {client.get('days_left', '∞')} дн."
        )
        for aid in admin_ids:
            try:
                await bot.send_message(
                    aid,
                    admin_text,
                    parse_mode="HTML",
                    reply_markup=admin_renew_request_kb(
                        str(client["id"]), call.from_user.id
                    ),
                )
            except Exception as exc:
                logger.warning("Failed to notify admin %s: %s", aid, exc)

        await call.answer("Заявка отправлена администратору!", show_alert=True)

    @router.callback_query(F.data == "menu:request")
    async def cb_access_request(call: CallbackQuery, bot: Bot) -> None:
        if not call.from_user:
            return
        if not admin_ids:
            await call.answer("Администраторы не настроены в боте.", show_alert=True)
            return
        wait_sec = _check_request_cooldown(call.from_user.id, "request")
        if wait_sec > 0:
            await call.answer(
                f"Запрос уже отправлен. Повторно можно через {wait_sec} сек.",
                show_alert=True,
            )
            return
        _pending_request_users[call.from_user.id] = (
            call.from_user.username,
            call.from_user.first_name,
            call.from_user.last_name,
        )
        user_label = (
            f"@{call.from_user.username}"
            if call.from_user.username
            else html.escape(call.from_user.full_name)
        )
        admin_text = (
            "<b>📩 Запрос нового доступа</b>\n\n"
            f"Пользователь: {user_label}\n"
            f"Telegram ID: <code>{call.from_user.id}</code>"
        )
        for aid in admin_ids:
            try:
                await bot.send_message(
                    aid,
                    admin_text,
                    parse_mode="HTML",
                    reply_markup=admin_access_request_kb(call.from_user.id),
                )
            except Exception as exc:
                logger.warning("Failed to notify admin %s: %s", aid, exc)

        await call.answer("Запрос отправлен администратору!", show_alert=True)

    # --- Admin handlers ---

    async def render_admin_summary() -> str:
        health = await panel.health()
        return (
            f"🛠 <b>Админ-панель · {html.escape(settings.brand_name)}</b>\n\n"
            "<blockquote>"
            f"🖥 <b>Серверов:</b> {health.get('servers_total', 0)}\n"
            f"👥 <b>Клиентов всего:</b> {health.get('clients_total', 0)}\n"
            f"🆔 <b>С привязкой Telegram:</b> {health.get('clients_with_tg', 0)}"
            "</blockquote>\n\n"
            "Выберите раздел ниже:"
        )

    @router.message(Command("admin"))
    async def cmd_admin(message: Message) -> None:
        if not message.from_user or not is_admin(message.from_user.id):
            return
        try:
            text = await render_admin_summary()
        except Exception as exc:
            text = f"⚠️ Ошибка связи с панелью: <code>{html.escape(str(exc))}</code>"
        await message.answer(text, parse_mode="HTML", reply_markup=admin_menu_kb())

    @router.callback_query(F.data == "adm:noop")
    async def cb_admin_noop(call: CallbackQuery) -> None:
        await call.answer()

    @router.callback_query(F.data == "adm:menu")
    async def cb_admin_menu(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id) or not call.message:
            await call.answer("Нет прав", show_alert=True)
            return
        try:
            text = await render_admin_summary()
        except Exception as exc:
            text = f"⚠️ Ошибка связи с панелью: <code>{html.escape(str(exc))}</code>"
        changed = await safe_edit(call, text, reply_markup=admin_menu_kb())
        await call.answer("Сводка актуальна" if not changed else None)

    @router.callback_query(F.data.startswith("adm:u:"))
    async def cb_admin_users(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id) or not call.message:
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            items = await panel.list_users()
        except Exception as exc:
            await call.answer(f"Ошибка: {exc}", show_alert=True)
            return
        if not items:
            text = "👥 <b>Клиенты</b>\n\nСписок пока пуст."
            kb = admin_menu_kb()
        else:
            active_cnt = sum(1 for r in items if r["client"].get("status") == "active")
            text = (
                f"👥 <b>Клиенты ({len(items)})</b>\n"
                f"Активных: <b>{active_cnt}</b> · нажмите на клиента, чтобы открыть карточку:"
            )
            kb = admin_clients_list_kb(items, page=page)
        await call.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        await call.answer()

    @router.callback_query(F.data == "adm:expiring")
    async def cb_admin_expiring(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id) or not call.message:
            await call.answer("Нет прав", show_alert=True)
            return
        try:
            items = await panel.list_expiring(within_days=3)
        except Exception as exc:
            await call.answer(f"Ошибка: {exc}", show_alert=True)
            return
        if not items:
            text = "⏳ <b>Истекают в ближайшие 3 дня</b>\n\nНи у кого срок не истекает."
            kb = admin_menu_kb()
        else:
            text = (
                f"⏳ <b>Истекают в ближайшие 3 дня ({len(items)})</b>\n"
                "Нажмите на клиента для быстрого продления:"
            )
            kb = admin_expiring_list_kb(items)
        await call.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        await call.answer()

    async def show_client_card(call: CallbackQuery, client_id: str, back_page: int) -> None:
        if not call.message:
            return
        bundle = await panel.get_user(client_id)
        if not bundle:
            await call.answer("Клиент не найден", show_alert=True)
            return
        await call.message.edit_text(
            render_admin_client_card(bundle),
            parse_mode="HTML",
            reply_markup=admin_client_card_kb(bundle, back_page=back_page),
        )

    @router.callback_query(F.data.startswith("ac:"))
    async def cb_admin_card(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) < 2:
            return
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            await show_client_card(call, client_id, back_page)
        except Exception as exc:
            await call.answer(f"Ошибка: {exc}", show_alert=True)
            return
        await call.answer()

    @router.callback_query(F.data.startswith("ar:"))
    async def cb_admin_card_renew(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) < 3:
            return
        client_id = parts[1]
        days = int(parts[2])
        back_page = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else 0
        try:
            current = await panel.get_user(client_id)
            should_reset = bool(
                current and current.get("client", {}).get("status") == "quota_exceeded"
            )
            updated = await panel.renew_user(
                client_id,
                add_days=None if days == 0 else days,
                set_unlimited_time=(days == 0),
                reset_traffic=should_reset,
                payment_note="",
            )
            if call.message:
                await call.message.edit_text(
                    render_admin_client_card(updated),
                    parse_mode="HTML",
                    reply_markup=admin_client_card_kb(updated, back_page=back_page),
                )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        await call.answer("Установлен бессрочный доступ" if days == 0 else f"Продлено на +{days} дн.")

    @router.callback_query(F.data.startswith("ar_rst:"))
    async def cb_admin_card_reset_traffic(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) < 2:
            return
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            updated = await panel.renew_user(
                client_id,
                add_days=None,
                set_unlimited_time=False,
                reset_traffic=True,
                payment_note="",
            )
            if call.message:
                await call.message.edit_text(
                    render_admin_client_card(updated),
                    parse_mode="HTML",
                    reply_markup=admin_client_card_kb(updated, back_page=back_page),
                )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        await call.answer("Счётчик трафика сброшен, доступ активен")

    @router.callback_query(F.data.startswith("ar_lim:"))
    async def cb_admin_card_traffic_limit(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) < 2:
            return
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            current = await panel.get_user(client_id)
            if not current:
                await call.answer("Клиент не найден", show_alert=True)
                return
            cur_bytes = int(current["client"].get("traffic_limit_bytes") or 0)
            cur_gb = round(cur_bytes / (1024**3)) if cur_bytes > 0 else 0
            steps = [0, 50, 100, 250, 500, 1000]
            next_gb = steps[(steps.index(cur_gb) + 1) % len(steps)] if cur_gb in steps else 100
            updated = await panel.renew_user(
                client_id,
                add_days=None,
                set_unlimited_time=False,
                traffic_limit_gb=next_gb,
                payment_note="",
            )
            if call.message:
                await call.message.edit_text(
                    render_admin_client_card(updated),
                    parse_mode="HTML",
                    reply_markup=admin_client_card_kb(updated, back_page=back_page),
                )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        await call.answer(f"Лимит трафика: {next_gb} ГБ" if next_gb > 0 else "Лимит трафика: ∞")

    @router.callback_query(F.data.startswith("at:"))
    async def cb_admin_card_toggle(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            current = await panel.get_user(client_id)
            if not current:
                await call.answer("Клиент не найден", show_alert=True)
                return
            next_enabled = not bool(current["client"].get("enabled", True))
            updated = await panel.update_user(client_id, enabled=next_enabled)
            if call.message:
                await call.message.edit_text(
                    render_admin_client_card(updated),
                    parse_mode="HTML",
                    reply_markup=admin_client_card_kb(updated, back_page=back_page),
                )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        await call.answer("Доступ включён" if next_enabled else "Доступ отключён")

    @router.callback_query(F.data.startswith("aw:"))
    async def cb_admin_card_warp(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            current = await panel.get_user(client_id)
            if not current:
                await call.answer("Клиент не найден", show_alert=True)
                return
            next_warp = not bool(current["client"].get("use_warp", False))
            updated = await panel.update_user(client_id, use_warp=next_warp)
            if call.message:
                await call.message.edit_text(
                    render_admin_client_card(updated),
                    parse_mode="HTML",
                    reply_markup=admin_client_card_kb(updated, back_page=back_page),
                )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        await call.answer("WARP включён" if next_warp else "WARP выключен")

    @router.callback_query(F.data.startswith("ad:"))
    async def cb_admin_card_devices(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        steps = [0, 1, 2, 3, 5]
        try:
            current = await panel.get_user(client_id)
            if not current:
                await call.answer("Клиент не найден", show_alert=True)
                return
            cur_dev = int(current["client"].get("max_devices") or 0)
            idx = steps.index(cur_dev) if cur_dev in steps else 0
            next_dev = steps[(idx + 1) % len(steps)]
            updated = await panel.update_user(client_id, max_devices=next_dev)
            if call.message:
                await call.message.edit_text(
                    render_admin_client_card(updated),
                    parse_mode="HTML",
                    reply_markup=admin_client_card_kb(updated, back_page=back_page),
                )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        await call.answer(f"Лимит устройств: ≤{next_dev}" if next_dev > 0 else "Лимит устройств снят (∞)")

    @router.callback_query(F.data.startswith("aq:"))
    async def cb_admin_card_qr(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id) or not call.message:
            await call.answer("Нет прав", show_alert=True)
            return
        client_id = (call.data or "").split(":")[1]
        bundle = await panel.get_user(client_id)
        sub_url = bundle.get("sub_url") if bundle else None
        if not sub_url or not bundle:
            await call.answer("Ссылка подписки недоступна", show_alert=True)
            return
        png_bytes = make_qr_png(str(sub_url))
        await call.message.answer_photo(
            BufferedInputFile(png_bytes, filename=f"qr-{bundle['client']['name']}.png"),
            caption=f"QR-код для <b>{html.escape(str(bundle['client']['name']))}</b>",
            parse_mode="HTML",
        )
        await call.answer()

    @router.callback_query(F.data.startswith("ax:"))
    async def cb_admin_card_delete_ask(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id) or not call.message:
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        bundle = await panel.get_user(client_id)
        if not bundle:
            await call.answer("Клиент не найден", show_alert=True)
            return
        name = html.escape(str(bundle["client"]["name"]))
        await call.message.edit_text(
            f"⚠️ <b>Удалить клиента «{name}»?</b>\n\n"
            "Доступ и ссылка подписки будут отозваны на всех подключённых серверах.",
            parse_mode="HTML",
            reply_markup=admin_delete_confirm_kb(client_id, back_page=back_page),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("axc:"))
    async def cb_admin_card_delete_confirm(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id) or not call.message:
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        client_id = parts[1]
        back_page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        try:
            await panel.delete_user(client_id)
            items = await panel.list_users()
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        if not items:
            await call.message.edit_text(
                "✅ Клиент удалён. Список клиентов пуст.",
                reply_markup=admin_menu_kb(),
            )
        else:
            await call.message.edit_text(
                f"✅ Клиент удалён.\n\n👥 <b>Клиенты ({len(items)})</b>:",
                parse_mode="HTML",
                reply_markup=admin_clients_list_kb(items, page=back_page),
            )
        await call.answer("Клиент удалён")

    @router.callback_query(F.data.startswith("adm:renew:"))
    async def cb_admin_approve_renew(call: CallbackQuery, bot: Bot) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) != 5:
            await call.answer("Некорректные данные", show_alert=True)
            return
        _, _, client_id, days_str, user_tg_str = parts
        days = int(days_str)
        user_tg_id = int(user_tg_str)
        try:
            updated = await panel.renew_user(
                client_id, add_days=days, payment_note=f"Продлено через бота (+{days}д)"
            )
        except PanelApiError as exc:
            await call.answer(exc.detail, show_alert=True)
            return
        if call.message:
            await call.message.edit_text(
                f"✅ Продлено на +{days} дн. для <code>{html.escape(str(updated['client']['name']))}</code>.",
                parse_mode="HTML",
            )
        try:
            await bot.send_message(
                user_tg_id,
                f"✅ Ваш доступ продлён на <b>+{days} дн.</b> Нажмите /start для проверки.",
                parse_mode="HTML",
            )
        except Exception:
            pass
        await call.answer("Продлено!")

    @router.callback_query(F.data.startswith("adm:grant:"))
    async def cb_admin_grant_legacy(call: CallbackQuery) -> None:
        """Backward-compatible entry for older request messages: open protocol picker first."""
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) != 4:
            await call.answer("Некорректные данные", show_alert=True)
            return
        user_tg_id = int(parts[2])
        days = int(parts[3])
        protos = mask_to_protocols(DEFAULT_GRANT_MASK)
        await safe_edit(
            call,
            render_grant_protocol_picker_text(user_tg_id, days, protos),
            reply_markup=admin_grant_protocols_kb(user_tg_id, days, DEFAULT_GRANT_MASK),
        )
        await call.answer("Выберите протоколы")

    @router.callback_query(F.data.startswith("adm:gp:"))
    async def cb_admin_grant_pick_protocols(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) != 5:
            await call.answer("Некорректные данные", show_alert=True)
            return
        user_tg_id = int(parts[2])
        days = int(parts[3])
        mask = int(parts[4])
        protos = mask_to_protocols(mask)
        await safe_edit(
            call,
            render_grant_protocol_picker_text(user_tg_id, days, protos),
            reply_markup=admin_grant_protocols_kb(user_tg_id, days, mask),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("adm:gb:"))
    async def cb_admin_grant_back(call: CallbackQuery) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) != 3:
            return
        user_tg_id = int(parts[2])
        await safe_edit(
            call,
            f"<b>📩 Запрос нового доступа</b>\n\nTelegram ID: <code>{user_tg_id}</code>",
            reply_markup=admin_access_request_kb(user_tg_id),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("adm:gc:"))
    async def cb_admin_grant_confirm(call: CallbackQuery, bot: Bot) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) != 5:
            await call.answer("Некорректные данные", show_alert=True)
            return
        user_tg_id = int(parts[2])
        days = int(parts[3])
        mask = int(parts[4])
        selected_protocols = mask_to_protocols(mask)
        if not selected_protocols:
            await call.answer("Выберите хотя бы один протокол", show_alert=True)
            return

        if user_tg_id in grants_in_progress:
            await answer_callback(call, "Доступ уже оформляется")
            return

        grants_in_progress.add(user_tg_id)
        try:
            await answer_callback(call, "Принято")
            if call.message:
                await safe_edit(call, "Принято", reply_markup=None)
            task = asyncio.create_task(_deliver_granted_access(
                call, bot, user_tg_id=user_tg_id, days=days, mask=mask,
                selected_protocols=selected_protocols,
            ))
        except BaseException:
            grants_in_progress.discard(user_tg_id)
            raise
        task.add_done_callback(lambda _: grants_in_progress.discard(user_tg_id))
        _track_grant_task(task)

    async def _deliver_granted_access(
        call: CallbackQuery,
        bot: Bot,
        *,
        user_tg_id: int,
        days: int,
        mask: int,
        selected_protocols: list[str],
    ) -> None:
        cached_user = _pending_request_users.get(user_tg_id)
        tg_username, tg_first, tg_last = cached_user if cached_user else (None, None, None)
        if not tg_username and not tg_first and not tg_last:
            get_chat = getattr(bot, "get_chat", None)
            if callable(get_chat):
                try:
                    chat = await get_chat(user_tg_id)
                    tg_username = getattr(chat, "username", None)
                    tg_first = getattr(chat, "first_name", None)
                    tg_last = getattr(chat, "last_name", None)
                except Exception as exc:
                    logger.debug("get_chat(%s) failed: %s", user_tg_id, exc)

        client_name = build_tg_client_name(
            user_tg_id,
            username=tg_username,
            first_name=tg_first,
            last_name=tg_last,
        )
        full_name_orig = " ".join(p.strip() for p in (tg_first or "", tg_last or "") if p and p.strip())
        clean_handle = f"@{tg_username.strip().lstrip('@')}" if (tg_username and tg_username.strip()) else ""
        if clean_handle:
            payment_note = f"{clean_handle} · Выдано через бота ({days}д)"
            client_notes = f"Telegram: {clean_handle}" + (f" ({full_name_orig})" if full_name_orig else "")
        elif full_name_orig:
            payment_note = f"{full_name_orig} · Выдано через бота ({days}д)"
            client_notes = f"Telegram: {full_name_orig}"
        else:
            payment_note = f"Выдано через бота ({days}д)"
            client_notes = ""

        apply_timeout = settings.apply_timeout_seconds
        try:
            try:
                created = await panel.create_user(
                    name=client_name,
                    tg_id=str(user_tg_id),
                    duration_days=days,
                    enabled_protocols=selected_protocols,
                    payment_note=payment_note,
                    notes=client_notes,
                )
            except PanelApiError as conflict_exc:
                if conflict_exc.status_code == 409 and not client_name.startswith("tg-"):
                    fallback_name = f"{client_name[:48]}-{str(user_tg_id)[-4:]}"
                    created = await panel.create_user(
                        name=fallback_name,
                        tg_id=str(user_tg_id),
                        duration_days=days,
                        enabled_protocols=selected_protocols,
                        payment_note=payment_note,
                        notes=client_notes,
                    )
                else:
                    raise
        except PanelApiError as exc:
            if call.message:
                await safe_edit(
                    call,
                    f"❌ <b>Не удалось выдать доступ</b> для <code>{user_tg_id}</code>.\n"
                    f"Причина: <code>{html.escape(exc.detail)}</code>",
                    reply_markup=admin_grant_protocols_kb(user_tg_id, days, mask),
                )
            return
        except Exception as exc:
            # The panel creates the client first and applies it on the nodes afterwards, so it can
            # finish the grant after the bot has stopped waiting. Never call that a failure without
            # looking: retrying would then collide with the client that already exists.
            reason = str(exc).strip() or type(exc).__name__
            if isinstance(exc, httpx.TimeoutException):
                lost_after = f"Панель не успела ответить за {apply_timeout:g} с"
            else:
                lost_after = f"Связь с панелью прервалась: <code>{html.escape(reason)}</code>"

            existing_name = ""
            lookup_failed = False
            try:
                found = await panel.get_user_by_tg(str(user_tg_id))
            except Exception:
                lookup_failed = True
                found = None
            client = found.get("client") if isinstance(found, dict) else None
            if isinstance(client, dict) and client.get("name"):
                existing_name = str(client["name"])

            if call.message:
                if existing_name:
                    await safe_edit(
                        call,
                        "⚠️ <b>Доступ, возможно, уже выдан</b> для "
                        f"<code>{user_tg_id}</code>.\n"
                        f"{lost_after}, но в панели уже есть клиент "
                        f"«<code>{html.escape(existing_name)}</code>» для этого пользователя.\n"
                        "Проверьте в панели, применился ли он на серверах. Пользователь может взять "
                        "подписку сам: /start → «Моя подписка / QR».",
                        reply_markup=admin_grant_protocols_kb(user_tg_id, days, mask),
                    )
                else:
                    what_next = (
                        "Не удалось проверить, создан ли клиент в панели — проверьте вручную."
                        if lookup_failed
                        else "Клиента в панели нет — повторите выдачу."
                    )
                    await safe_edit(
                        call,
                        f"❌ <b>Не удалось выдать доступ</b> для <code>{user_tg_id}</code>.\n"
                        f"{lost_after}. {what_next}",
                        reply_markup=admin_grant_protocols_kb(user_tg_id, days, mask),
                    )
            return

        created_client = created.get("client") or {}
        actual_name = str(created_client.get("name") or client_name)
        actual_protocols = list(created_client.get("enabled_protocols") or selected_protocols)
        protos_label = format_protocols_list(actual_protocols)
        sync_confirmed = bool(created.get("sync_confirmed", True))
        synced_servers = int(created.get("synced_servers") or 0)
        sync_errors = [str(e) for e in (created.get("sync_errors") or [])]

        if not sync_confirmed:
            err_block = (
                "\n".join(f"• {html.escape(e)}" for e in sync_errors)
                if sync_errors
                else "• Применение на VPS не подтверждено"
            )
            if call.message:
                await safe_edit(
                    call,
                    "⚠️ <b>Пользователь создан в панели, но выдача на VPS не подтверждена</b>\n\n"
                    f"Клиент: <code>{html.escape(actual_name)}</code> ({days} дн.)\n"
                    f"Протоколы: <code>{html.escape(protos_label)}</code>\n"
                    f"Проблемы:\n{err_block}\n\n"
                    "Уведомление «Доступ открыт» пользователю <b>не отправлено</b>. "
                    "Подключите VPS и выполните синхронизацию в панели.",
                )
            return

        sub_url = created.get("sub_url")
        has_sub_protos = bool(set(actual_protocols) & {"vless_xhttp", "vless_vision", "hysteria2"})
        user_text = render_access_granted_text(
            settings.brand_name,
            days=days,
            protocols=actual_protocols,
            sub_url=str(sub_url) if sub_url else None,
        )

        notify_ok = False
        notify_err = ""
        try:
            await bot.send_message(
                user_tg_id,
                user_text,
                parse_mode="HTML",
                reply_markup=main_menu_kb(has_access=True, is_admin=is_admin(user_tg_id)),
            )
            if sub_url and has_sub_protos:
                png_bytes = make_qr_png(str(sub_url))
                await bot.send_photo(
                    user_tg_id,
                    BufferedInputFile(png_bytes, filename="subscription-qr.png"),
                    caption="📱 QR-код подписки — отсканируйте в Happ или Hiddify.",
                )
            notify_ok = True
        except Exception as exc:
            notify_err = str(exc)
            logger.warning("Failed to send granted access to user %s: %s", user_tg_id, exc)

        sync_line = f"Применено на серверах: <b>{synced_servers}</b>\n" if synced_servers > 0 else ""
        notify_line = (
            "📩 Пользователю отправлены «Доступ открыт», ссылка, QR-код и инструкция."
            if notify_ok and sub_url and has_sub_protos
            else (
                "📩 Пользователю отправлены «Доступ открыт» и инструкция."
                if notify_ok
                else f"⚠️ Не удалось доставить сообщение пользователю в личку: <code>{html.escape(notify_err)}</code>"
            )
        )
        if call.message:
            await safe_edit(
                call,
                "✅ <b>Пользователь добавлен и доступ выдан</b>\n\n"
                f"Клиент: <code>{html.escape(actual_name)}</code>\n"
                f"Срок: <b>{days} дн.</b>\n"
                f"Протоколы: <code>{html.escape(protos_label)}</code>\n"
                f"{sync_line}"
                f"{notify_line}",
            )

    @router.callback_query(F.data.startswith("adm:reject:"))
    async def cb_admin_reject(call: CallbackQuery, bot: Bot) -> None:
        if not call.from_user or not is_admin(call.from_user.id):
            await call.answer("Нет прав", show_alert=True)
            return
        parts = (call.data or "").split(":")
        if len(parts) != 3:
            return
        user_tg_id = int(parts[2])
        if call.message:
            await call.message.edit_text("❌ Заявка отклонена.")
        try:
            await bot.send_message(
                user_tg_id,
                "К сожалению, ваша заявка была отклонена администратором.",
            )
        except Exception:
            pass
        await call.answer("Отклонено")

    return router
