from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.docker_ctl import DockerController
from app.state import AgentState


class DriverStatus(BaseModel):
    name: str
    title: str
    description: str
    enabled: bool
    container_name: str
    state: str
    running: bool
    config_rendered: bool
    details: dict[str, Any] = {}


class ServiceDriver(ABC):
    name: str
    title: str
    description: str
    container_name: str

    def __init__(self, data_dir: Path, docker: DockerController) -> None:
        self.data_dir = Path(data_dir)
        self.docker = docker

    @staticmethod
    def _atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # An existing file is overwritten in place. Docker bind-mounts a single file by
        # inode; replacing the path would leave the container reading the old file.
        if path.is_file() and not path.is_symlink():
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(content, encoding="utf-8")
            os.chmod(tmp, mode)
            with tmp.open("rb") as src, path.open("wb") as dest:
                dest.write(src.read())
                dest.flush()
                os.fsync(dest.fileno())
            os.chmod(path, mode)
            tmp.unlink(missing_ok=True)
            return
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    @abstractmethod
    def render_configs(self, state: AgentState) -> dict[str, str]:
        """Render and write configuration files under data_dir; return map of filename -> content."""

    @abstractmethod
    def is_enabled(self, state: AgentState) -> bool:
        pass

    @abstractmethod
    def primary_config_path(self) -> Path:
        pass

    def details(self, state: AgentState) -> dict[str, Any]:
        return {}

    def status(self, state: AgentState) -> DriverStatus:
        cstatus = self.docker.inspect_container(self.container_name)
        return DriverStatus(
            name=self.name,
            title=self.title,
            description=self.description,
            enabled=self.is_enabled(state),
            container_name=self.container_name,
            state=cstatus.state,
            running=cstatus.running,
            config_rendered=self.primary_config_path().is_file(),
            details=self.details(state),
        )

    def perform_action(self, action: str, state: AgentState) -> tuple[bool, str]:
        if action == "apply":
            self.render_configs(state)
            return True, f"Конфигурация {self.name} обновлена"
        return self.docker.action(self.container_name, action)
