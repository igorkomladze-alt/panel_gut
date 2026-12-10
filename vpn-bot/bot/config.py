from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class BotSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GUTBOT_",
        extra="ignore",
    )

    bot_token: str = ""
    panel_api_url: str = "http://127.0.0.1:8797/api/bot/v1"
    panel_api_token: str = ""
    admin_tg_ids: str = ""
    brand_name: str = "GutVPN"
    support_contact: str = ""
    expiring_check_hours: int = 12
    # Every change of a client makes the panel re-apply clients on each node before it answers, and
    # a node restarts its services for that, so such calls legitimately take tens of seconds.
    apply_timeout_seconds: float = 90.0

    def parsed_admin_ids(self) -> set[int]:
        result: set[int] = set()
        for raw in self.admin_tg_ids.replace(";", ",").split(","):
            chunk = raw.strip()
            if chunk.isdigit():
                result.add(int(chunk))
        return result


def get_bot_settings() -> BotSettings:
    return BotSettings()
