from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VPSPANEL_",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8797
    db_path: Path = BASE_DIR / "data" / "vpspanel.db"
    panel_password_file: Path | None = None
    protected_hosts_path: Path | None = None
    require_protected_hosts: bool = False
    ssh_config_path: Path = Path.home() / ".ssh" / "config"
    default_agent_port: int = 7777
    local_agent_data_dir: Path | None = None
    local_agent_port: int = Field(default=7777, ge=1, le=65535)
    tunnel_port_start: int = 17700
    tunnel_port_end: int = 17999
    agent_timeout_seconds: float = 15.0
    stats_poll_interval_seconds: float = 60.0
    enable_watchdog: bool = True
    bot_api_token: str = ""
    cors_origins: list[str] = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]


def installed_version() -> str:
    """Product version of this installation, not the old package default."""
    from_env = os.environ.get("VPSPANEL_VERSION", "").strip()
    if from_env:
        return from_env
    version_file = BASE_DIR.parent / "VERSION"
    if version_file.is_file():
        text = version_file.read_text(encoding="utf-8").strip()
        if text:
            return text
    return "0"


def get_settings() -> Settings:
    return Settings()
