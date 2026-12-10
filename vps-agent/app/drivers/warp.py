from __future__ import annotations

from pathlib import Path
from typing import Any

from app.drivers.base import ServiceDriver
from app.state import AgentState


class WarpDriver(ServiceDriver):
    name = "warp"
    title = "Cloudflare WARP (SOCKS5 egress)"
    description = "Локальный WARP SOCKS5 (127.0.0.1:40000) для индивидуального выхода выбранных клиентов."
    container_name = "vpspanel-warp"

    def is_enabled(self, state: AgentState) -> bool:
        return state.stack.warp.enabled

    def primary_config_path(self) -> Path:
        return self.data_dir / "warp" / "warp.env"

    def details(self, state: AgentState) -> dict[str, Any]:
        warp = state.stack.warp
        warp_clients = [c.name for c in state.clients if c.use_warp and c.is_currently_allowed()]
        return {
            "socks_listen": f"127.0.0.1:{warp.socks_port}",
            "assigned_clients": warp_clients,
        }

    def render_configs(self, state: AgentState) -> dict[str, str]:
        rendered = "WARP_SLEEP=2\n"
        self._atomic_write(self.primary_config_path(), rendered, mode=0o644)
        return {"warp.env": rendered}
