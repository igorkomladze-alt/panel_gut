from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.drivers.base import ServiceDriver
from app.state import AgentState


class CascadeDriver(ServiceDriver):
    """Stage 3 placeholder driver for Entry -> Exit VPS cascade routing."""

    name = "cascade"
    title = "Cascade (Входной → Выходной VPS)"
    description = "Каскадная маршрутизация Сервер 1 → Сервер 2 с автопереключением на резервный выход."
    container_name = "vpspanel-xray"

    def is_enabled(self, state: AgentState) -> bool:
        return False

    def primary_config_path(self) -> Path:
        return self.data_dir / "cascade" / "cascade.json"

    def render_configs(self, state: AgentState) -> dict[str, str]:
        payload: dict[str, Any] = {"enabled": False, "chains": []}
        rendered = json.dumps(payload, indent=2) + "\n"
        self._atomic_write(self.primary_config_path(), rendered, mode=0o644)
        return {"cascade.json": rendered}
