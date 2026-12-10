from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.drivers.base import ServiceDriver
from app.state import AgentState


class AdGuardDriver(ServiceDriver):
    name = "adguard"
    title = "AdGuard Home (DNS AdBlock)"
    description = "Локальный DNS-фильтр рекламы и трекеров (127.0.0.1:5353) для клиентов Xray и Hysteria2."
    container_name = "vpspanel-adguard"

    def is_enabled(self, state: AgentState) -> bool:
        return state.stack.adguard.enabled

    def primary_config_path(self) -> Path:
        return self.data_dir / "adguard" / "conf" / "AdGuardHome.yaml"

    def details(self, state: AgentState) -> dict[str, Any]:
        ag = state.stack.adguard
        return {
            "dns_listen": f"127.0.0.1:{ag.dns_port}",
            "web_listen": f"127.0.0.1:{ag.web_port}",
            "filters_count": 2,
        }

    def render_configs(self, state: AgentState) -> dict[str, str]:
        ag = state.stack.adguard
        (self.data_dir / "adguard" / "work").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "adguard" / "conf").mkdir(parents=True, exist_ok=True)

        cfg: dict[str, Any] = {
            "http": {
                "address": f"127.0.0.1:{ag.web_port}",
            },
            "users": [],
            "dns": {
                "bind_hosts": ["127.0.0.1"],
                "port": ag.dns_port,
                "anonymize_client_ip": True,
                "protection_enabled": True,
                "filtering_enabled": True,
                "upstream_dns": [
                    "https://dns.cloudflare.com/dns-query",
                    "https://dns.quad9.net/dns-query",
                ],
                "bootstrap_dns": ["1.1.1.1", "9.9.9.9"],
                "cache_size": 4194304,
                "ratelimit": 0,
                "enable_dnssec": True,
            },
            "filters": [
                {
                    "enabled": True,
                    "url": "https://adguardteam.github.io/HostlistsRegistry/assets/filter_1.txt",
                    "name": "AdGuard DNS filter",
                    "id": 1,
                },
                {
                    "enabled": True,
                    "url": "https://adguardteam.github.io/HostlistsRegistry/assets/filter_27.txt",
                    "name": "OISD Blocklist Big",
                    "id": 2,
                },
            ],
            "schema_version": 28,
        }
        rendered = yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)
        self._atomic_write(self.primary_config_path(), rendered, mode=0o644)
        return {"AdGuardHome.yaml": rendered}
