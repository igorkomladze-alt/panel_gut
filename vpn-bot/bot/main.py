from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import socket
import sys
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import TelegramMethod

from bot.config import BotSettings, get_bot_settings
from bot.handlers import create_router, settle_grant_tasks
from bot.panel_client import PanelApiClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("gutpanel.bot")


def build_panel_client(settings: BotSettings) -> PanelApiClient:
    return PanelApiClient(
        base_url=settings.panel_api_url,
        api_token=settings.panel_api_token,
        apply_timeout=settings.apply_timeout_seconds,
    )


async def _expiring_notifier(
    bot: Bot,
    panel: PanelApiClient,
    admin_ids: set[int],
    interval_hours: int,
) -> None:
    if not admin_ids or interval_hours <= 0:
        return
    await asyncio.sleep(30)
    while True:
        try:
            expiring = await panel.list_expiring(within_days=3)
            if expiring:
                lines = ["<b>⏳ Истекают в ближайшие 3 дня:</b>"]
                for row in expiring[:15]:
                    c = row["client"]
                    lines.append(
                        f"• <code>{html.escape(str(c['name']))}</code> — {c.get('days_left', 0)} дн."
                    )
                text = "\n".join(lines)
                for aid in admin_ids:
                    with contextlib.suppress(Exception):
                        await bot.send_message(aid, text, parse_mode="HTML")
        except Exception as exc:
            logger.warning("Expiring check failed: %s", exc)
        await asyncio.sleep(max(1, interval_hours) * 3600)


class ResilientAiohttpSession(AiohttpSession):
    """Force IPv4 (VPS often lacks working IPv6) and retry transient TelegramNetworkError resets."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._connector_init["family"] = socket.AF_INET

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
        delays = (0.3, 0.8)
        for attempt in range(len(delays) + 1):
            try:
                return await super().make_request(bot, method, timeout=timeout)
            except TelegramNetworkError as exc:
                if attempt >= len(delays):
                    raise
                logger.warning(
                    "TelegramNetworkError on %s (attempt %d/%d): %s — retrying",
                    type(method).__name__,
                    attempt + 1,
                    len(delays) + 1,
                    exc,
                )
                await asyncio.sleep(delays[attempt])


async def main() -> None:
    settings = get_bot_settings()
    if not settings.bot_token.strip():
        logger.error("GUTBOT_BOT_TOKEN is empty; exiting.")
        sys.exit(2)
    if not settings.panel_api_token.strip():
        logger.error("GUTBOT_PANEL_API_TOKEN is empty; exiting.")
        sys.exit(2)

    panel = build_panel_client(settings)
    bot = Bot(token=settings.bot_token, session=ResilientAiohttpSession())
    dp = Dispatcher()
    dp.include_router(create_router(settings, panel))

    notifier_task = asyncio.create_task(
        _expiring_notifier(
            bot,
            panel,
            settings.parsed_admin_ids(),
            settings.expiring_check_hours,
        )
    )
    logger.info(
        "Starting %s bot (panel=%s, admins=%d)",
        settings.brand_name,
        settings.panel_api_url,
        len(settings.parsed_admin_ids()),
    )
    try:
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        notifier_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await notifier_task
        await settle_grant_tasks()
        await panel.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
