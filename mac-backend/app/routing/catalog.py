from __future__ import annotations

from pydantic import BaseModel


class RoutingCategory(BaseModel):
    id: str
    title: str
    description: str
    direction_hint: str
    geosites: list[str] = []
    geoips: list[str] = []
    domains: list[str] = []


ROUTING_CATEGORIES: dict[str, RoutingCategory] = {
    "ru-blocked": RoutingCategory(
        id="ru-blocked",
        title="Заблокированные в РФ (Антизапрет / РКН)",
        description="Базы russia-v2ray-rules-dat (geosite:ru-blocked / antizapret).",
        direction_hint="vpn",
        geosites=["geosite:ru-blocked"],
    ),
    "youtube": RoutingCategory(
        id="youtube",
        title="YouTube и видео Google",
        description="YouTube, googlevideo, ytimg, youtu.be.",
        direction_hint="vpn",
        geosites=["geosite:youtube"],
        domains=["youtube.com", "googlevideo.com", "ytimg.com", "youtu.be"],
    ),
    "meta": RoutingCategory(
        id="meta",
        title="Instagram / Facebook / Threads",
        description="Сервисы и CDN Meta.",
        direction_hint="vpn",
        geosites=["geosite:meta"],
        domains=["instagram.com", "cdninstagram.com", "facebook.com", "fbcdn.net", "threads.net"],
    ),
    "discord": RoutingCategory(
        id="discord",
        title="Discord",
        description="Веб, голос и медиа-домены Discord.",
        direction_hint="vpn",
        geosites=["geosite:discord"],
        domains=["discord.com", "discord.gg", "discordapp.com", "discord.media"],
    ),
    "ai": RoutingCategory(
        id="ai",
        title="AI-сервисы (OpenAI, Claude, Gemini, Cursor)",
        description="ChatGPT, Anthropic Claude, Google AI/Gemini, Cursor, GitHub Copilot.",
        direction_hint="vpn",
        geosites=["geosite:openai"],
        domains=[
            "openai.com",
            "chatgpt.com",
            "oaistatic.com",
            "anthropic.com",
            "claude.ai",
            "gemini.google.com",
            "aistudio.google.com",
            "cursor.sh",
            "cursor.com",
            "copilot.github.com",
        ],
    ),
    "social": RoutingCategory(
        id="social",
        title="X (Twitter), LinkedIn, Telegram",
        description="Соцсети и мессенджеры с ограничениями.",
        direction_hint="vpn",
        geosites=["geosite:twitter"],
        domains=["x.com", "twitter.com", "twimg.com", "t.co", "linkedin.com"],
    ),
    "streaming": RoutingCategory(
        id="streaming",
        title="Стриминги (Netflix, Spotify, Twitch)",
        description="Зарубежные стриминговые и музыкальные платформы.",
        direction_hint="vpn",
        geosites=["geosite:netflix", "geosite:spotify", "geosite:twitch"],
        domains=["netflix.com", "spotify.com", "twitch.tv"],
    ),
    "ru-direct": RoutingCategory(
        id="ru-direct",
        title="Российские сервисы напрямую (банки, Госуслуги, маркетплейсы)",
        description="Исключения для прямого выхода без VPN (.ru, .su, .рф, geoip:ru).",
        direction_hint="direct",
        geosites=["geosite:category-ru", "geosite:yandex"],
        geoips=["geoip:ru"],
        domains=[
            "sberbank.ru",
            "tbank.ru",
            "alfabank.ru",
            "vtb.ru",
            "gosuslugi.ru",
            "ozon.ru",
            "wildberries.ru",
            "avito.ru",
        ],
    ),
}


def list_routing_categories() -> list[RoutingCategory]:
    return list(ROUTING_CATEGORIES.values())
