from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VPSAGENT_",
        extra="ignore",
    )

    data_dir: Path = Path("./data")
    host_data_dir: Path = Path("/opt/vpspanel/data")
    docker_binary: str = "docker"
    agent_version: str = "0.2.0"
    api_token: str = ""
    api_token_file: Path | None = None
    allow_unauthenticated: bool = False

    def resolve_api_token(self) -> str:
        if self.api_token.strip():
            return self.api_token.strip()
        if self.api_token_file and self.api_token_file.is_file():
            try:
                return self.api_token_file.read_text(encoding="utf-8").strip()
            except OSError:
                return ""
        return ""


def get_agent_settings() -> AgentSettings:
    return AgentSettings()
