from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.drivers.base import ServiceDriver
from app.runtime import has_letsencrypt_cert
from app.state import AgentState


class XrayDriver(ServiceDriver):
    name = "xray"
    title = "Xray-core (VLESS + REALITY)"
    description = "Двойной VLESS + REALITY (TCP Vision + XHTTP против ТСПУ) и Stats API."
    container_name = "vpspanel-xray"

    def is_enabled(self, state: AgentState) -> bool:
        return state.stack.xray.enabled

    def primary_config_path(self) -> Path:
        return self.data_dir / "xray" / "config.json"

    def details(self, state: AgentState) -> dict[str, Any]:
        xr = state.stack.xray
        gw = state.stack.gateway
        domain = gw.domain.strip()
        self_steal_active = bool(gw.self_steal and domain and has_letsencrypt_cert(self.data_dir, domain))
        return {
            "listen_port": xr.listen_port,
            "xhttp_listen_port": xr.xhttp_listen_port,
            "transport": xr.transport,
            "xhttp_mode": xr.xhttp_mode,
            "path": xr.path,
            "xhttp_padding_bytes": xr.xhttp_padding_bytes,
            "utls_fingerprint": xr.utls_fingerprint,
            "block_bittorrent": xr.block_bittorrent,
            "block_ru_traffic": xr.block_ru_traffic,
            "self_steal_active": self_steal_active,
            "reality_sni": domain if self_steal_active else xr.reality_sni,
            "xhttp_sni": domain if self_steal_active else xr.xhttp_sni,
            "reality_public_key": xr.reality_public_key,
            "reality_short_id": xr.reality_short_id,
            "reality_max_time_diff": xr.reality_max_time_diff,
            "keys_generated": xr.keys_generated,
            "enable_stats_api": xr.enable_stats_api,
            "enable_https_proxy": xr.enable_https_proxy,
            "https_proxy_port": xr.https_proxy_port,
            "adguard_dns_enabled": state.stack.adguard.enabled,
            "cascade_active": state.stack.cascade.enabled or any(c.enabled for c in state.stack.cascades),
            "cascade_id": state.stack.cascade.cascade_id,
            "cascade_name": state.stack.cascade.cascade_name,
            "active_cascades": [
                {
                    "cascade_id": c.cascade_id,
                    "cascade_name": c.cascade_name,
                    "inbound_tag": c.inbound_tag,
                    "inbound_path": c.inbound_path,
                    "inbound_port": c.inbound_port,
                }
                for c in state.stack.cascades
                if c.enabled and c.inbound_tag and c.inbound_path and c.inbound_port > 0
            ],
        }

    def render_configs(self, state: AgentState) -> dict[str, str]:
        xr = state.stack.xray
        gw = state.stack.gateway
        domain = gw.domain.strip()
        self_steal_active = bool(gw.self_steal and domain and has_letsencrypt_cert(self.data_dir, domain))

        vision_clients: list[dict[str, Any]] = []
        xhttp_clients: list[dict[str, Any]] = []

        for client in state.clients:
            if not client.is_currently_allowed():
                continue
            if client.is_protocol_allowed("vless_vision"):
                vision_clients.append(
                    {
                        "id": client.vless_uuid,
                        "flow": "xtls-rprx-vision",
                        "email": f"{client.name}@vpspanel.local",
                        "level": 0,
                    }
                )
            if client.is_protocol_allowed("vless_xhttp"):
                xhttp_clients.append(
                    {
                        "id": client.vless_uuid,
                        "email": f"{client.name}@vpspanel.local",
                        "level": 0,
                    }
                )

        bridge_uuid = xr.cascade_bridge_uuid.strip()
        if bridge_uuid:
            vision_clients.append(
                {
                    "id": bridge_uuid,
                    "flow": "xtls-rprx-vision",
                    "email": "__cascade_bridge__@vpspanel.local",
                    "level": 0,
                }
            )
            xhttp_clients.append(
                {
                    "id": bridge_uuid,
                    "email": "__cascade_bridge__@vpspanel.local",
                    "level": 0,
                }
            )

        vision_dest = (
            f"127.0.0.1:{gw.nginx_internal_port}" if self_steal_active else f"{xr.reality_sni}:443"
        )
        vision_server_names = [domain] if self_steal_active else [xr.reality_sni]

        # Per Xray 26.11.9 source: server xhttpSettings must NOT include `extra` (which overrides
        # top-level scMax* fields and is client-side xmux config).
        xhttp_cfg: dict[str, Any] = {
            "path": xr.path or "/xhttp",
            "mode": xr.xhttp_mode or "auto",
            "scMaxEachPostBytes": 1000000,
            "scMaxBufferedPosts": 30,
        }

        xhttp_stream_settings: dict[str, Any]
        if self_steal_active:
            # Behind local NGINX TLS terminator (location ^~ <path> -> grpc_pass h2c 127.0.0.1:10444)
            xhttp_stream_settings = {
                "network": "xhttp",
                "xhttpSettings": xhttp_cfg,
                "security": "none",
            }
        else:
            xhttp_stream_settings = {
                "network": "xhttp",
                "xhttpSettings": xhttp_cfg,
                "security": "reality",
                "realitySettings": {
                    "show": False,
                    "dest": f"{xr.xhttp_sni}:443",
                    "xver": 0,
                    "serverNames": [xr.xhttp_sni],
                    "privateKey": xr.reality_private_key,
                    "shortIds": [xr.reality_short_id],
                    "maxTimeDiff": xr.reality_max_time_diff,
                },
            }

        inbounds: list[dict[str, Any]] = [
            {
                "tag": "vless-vision-in",
                "listen": "127.0.0.1",
                "port": xr.listen_port,
                "protocol": "vless",
                "settings": {
                    "clients": vision_clients,
                    "decryption": "none",
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "show": False,
                        "dest": vision_dest,
                        "xver": 0,
                        "serverNames": vision_server_names,
                        "privateKey": xr.reality_private_key,
                        "shortIds": [xr.reality_short_id],
                        "maxTimeDiff": xr.reality_max_time_diff,
                    },
                },
                "sniffing": {
                    "enabled": True,
                    "destOverride": ["http", "tls", "quic"],
                },
            },
            {
                "tag": "vless-xhttp-in",
                "listen": "127.0.0.1",
                "port": xr.xhttp_listen_port,
                "protocol": "vless",
                "settings": {
                    "clients": xhttp_clients,
                    "decryption": "none",
                },
                "streamSettings": xhttp_stream_settings,
                "sniffing": {
                    "enabled": True,
                    "destOverride": ["http", "tls", "quic"],
                },
            },
        ]

        routing_rules: list[dict[str, Any]] = []
        if xr.enable_stats_api:
            inbounds.append(
                {
                    "tag": "xray-api-in",
                    "listen": "127.0.0.1",
                    "port": xr.stats_api_port,
                    "protocol": "dokodemo-door",
                    "settings": {"address": "127.0.0.1"},
                }
            )
            routing_rules.append(
                {
                    "type": "field",
                    "inboundTag": ["xray-api-in"],
                    "outboundTag": "xray-api",
                }
            )

        if state.stack.adguard.enabled:
            # Allow Xray's internal DNS resolver to query local AdGuard Home before the loopback SSRF block
            routing_rules.append(
                {
                    "type": "field",
                    "inboundTag": ["dns-internal"],
                    "outboundTag": "direct",
                }
            )

        # Security hardening: block SSRF to VPS loopback/private/unspecified subnets
        # (protects 127.0.0.1:7777 vps-agent, 0.0.0.0 -> loopback on Linux, Xray Stats API, WARP SOCKS)
        routing_rules.append(
            {
                "type": "field",
                "ip": [
                    "0.0.0.0/8",
                    "127.0.0.0/8",
                    "::/128",
                    "::1/128",
                    "169.254.0.0/16",
                    "100.64.0.0/10",
                    "fe80::/10",
                    "fc00::/7",
                    "10.0.0.0/8",
                    "172.16.0.0/12",
                    "192.168.0.0/16",
                ],
                "outboundTag": "block",
            }
        )
        routing_rules.append(
            {
                "type": "field",
                "domain": [
                    "localhost",
                    "full:localhost.localdomain",
                ],
                "outboundTag": "block",
            }
        )
        if xr.block_bittorrent:
            routing_rules.append(
                {
                    "type": "field",
                    "protocol": ["bittorrent"],
                    "outboundTag": "block",
                }
            )
        if xr.block_ru_traffic:
            routing_rules.append(
                {
                    "type": "field",
                    "ip": ["geoip:ru"],
                    "outboundTag": "block",
                }
            )
            routing_rules.append(
                {
                    "type": "field",
                    "domain": ["geosite:category-ru"],
                    "outboundTag": "block",
                }
            )

        if xr.enable_https_proxy:
            proxy_accounts = [
                {
                    "user": c.name,
                    "pass": c.hysteria2_password,
                }
                for c in state.clients
                if c.is_currently_allowed() and bool(c.enabled_protocols) and c.hysteria2_password
            ]
            domain = state.stack.gateway.domain.strip()
            if domain and has_letsencrypt_cert(self.data_dir, domain):
                ssl_cert = f"/etc/letsencrypt/live/{domain}/fullchain.pem"
                ssl_key = f"/etc/letsencrypt/live/{domain}/privkey.pem"
            else:
                ssl_cert = "/etc/vpspanel-certs/selfsigned.crt"
                ssl_key = "/etc/vpspanel-certs/selfsigned.key"

            # Bind publicly only when authenticated accounts exist; otherwise keep loopback-only
            inbounds.append(
                {
                    "tag": "https-proxy-in",
                    "listen": "0.0.0.0" if proxy_accounts else "127.0.0.1",
                    "port": xr.https_proxy_port,
                    "protocol": "http",
                    "settings": {
                        "accounts": proxy_accounts,
                        "allowTransparent": False,
                    },
                    "streamSettings": {
                        "network": "tcp",
                        "security": "tls",
                        "tlsSettings": {
                            "certificates": [
                                {
                                    "certificateFile": ssl_cert,
                                    "keyFile": ssl_key,
                                }
                            ]
                        },
                    },
                }
            )

        direct_outbound: dict[str, Any] = {"tag": "direct", "protocol": "freedom"}
        if state.stack.adguard.enabled:
            direct_outbound["settings"] = {"domainStrategy": "UseIP"}

        outbounds: list[dict[str, Any]] = [
            direct_outbound,
            {"tag": "block", "protocol": "blackhole"},
        ]
        warp_users = [
            f"{c.name}@vpspanel.local"
            for c in state.clients
            if c.use_warp and c.is_currently_allowed()
        ]
        if state.stack.warp.enabled:
            outbounds.append(
                {
                    "tag": "warp",
                    "protocol": "socks",
                    "settings": {
                        "servers": [
                            {
                                "address": "127.0.0.1",
                                "port": state.stack.warp.socks_port,
                            }
                        ]
                    },
                }
            )
            if warp_users:
                routing_rules.append(
                    {
                        "type": "field",
                        "user": warp_users,
                        "outboundTag": "warp",
                    }
                )

        active_isolated_cascades = [
            c
            for c in state.stack.cascades
            if c.enabled and c.inbound_tag and c.inbound_path and c.inbound_port > 0
        ]
        for c_item in active_isolated_cascades:
            c_xhttp_settings: dict[str, Any] = {
                "path": c_item.inbound_path,
                "mode": xr.xhttp_mode,
                "xPaddingBytes": xr.xhttp_padding_bytes,
            }
            if self_steal_active:
                c_stream: dict[str, Any] = {
                    "network": "xhttp",
                    "security": "none",
                    "xhttpSettings": c_xhttp_settings,
                }
            else:
                c_stream = {
                    "network": "xhttp",
                    "security": "reality",
                    "realitySettings": {
                        "show": False,
                        "dest": f"{xr.xhttp_sni}:443",
                        "xver": 0,
                        "serverNames": [xr.xhttp_sni],
                        "privateKey": xr.reality_private_key,
                        "shortIds": [xr.reality_short_id],
                        "maxTimeDiff": xr.reality_max_time_diff,
                    },
                    "xhttpSettings": c_xhttp_settings,
                }
            inbounds.append(
                {
                    "tag": c_item.inbound_tag,
                    "listen": "127.0.0.1",
                    "port": c_item.inbound_port,
                    "protocol": "vless",
                    "settings": {
                        "clients": xhttp_clients,
                        "decryption": "none",
                    },
                    "streamSettings": c_stream,
                    "sniffing": {
                        "enabled": True,
                        "destOverride": ["http", "tls", "quic"],
                    },
                }
            )

        cascade = state.stack.cascade
        merged_balancers: list[dict[str, Any]] = []
        observatory_selectors: list[str] = []
        observatory_probe_url = "https://www.gstatic.com/generate_204"
        observatory_interval = "15s"
        existing_tags = {o.get("tag") for o in outbounds}
        existing_balancer_tags: set[str] = set()

        def _append_cascade_block(c_cfg: Any) -> None:
            nonlocal observatory_probe_url, observatory_interval
            if not (c_cfg.enabled and c_cfg.outbounds):
                return
            for ob in c_cfg.outbounds:
                tag = ob.get("tag")
                if tag and tag not in existing_tags:
                    outbounds.append(ob)
                    existing_tags.add(tag)
            for rule in c_cfg.routing_rules:
                routing_rules.append(rule)
            for bal in c_cfg.balancers:
                btag = bal.get("tag")
                if btag and btag not in existing_balancer_tags:
                    merged_balancers.append(bal)
                    existing_balancer_tags.add(btag)
            if isinstance(c_cfg.observatory, dict):
                for sel in c_cfg.observatory.get("subjectSelector") or []:
                    if sel and sel not in observatory_selectors:
                        observatory_selectors.append(sel)
                if c_cfg.observatory.get("probeURL"):
                    observatory_probe_url = str(c_cfg.observatory["probeURL"])
                if c_cfg.observatory.get("probeInterval"):
                    observatory_interval = str(c_cfg.observatory["probeInterval"])

        for c_item in active_isolated_cascades:
            _append_cascade_block(c_item)
        _append_cascade_block(cascade)

        config: dict[str, Any] = {
            "log": {"loglevel": "warning"},
            "stats": {},
            "policy": {
                "levels": {
                    "0": {
                        "statsUserUplink": True,
                        "statsUserDownlink": True,
                        "statsUserOnline": True,
                    }
                },
                "system": {
                    "statsInboundUplink": True,
                    "statsInboundDownlink": True,
                },
            },
            "inbounds": inbounds,
            "outbounds": outbounds,
        }

        if state.stack.adguard.enabled:
            config["dns"] = {
                "tag": "dns-internal",
                "servers": [
                    {
                        "address": "127.0.0.1",
                        "port": state.stack.adguard.dns_port,
                    }
                ],
            }

        if observatory_selectors:
            config["observatory"] = {
                "subjectSelector": observatory_selectors,
                "probeURL": observatory_probe_url,
                "probeInterval": observatory_interval,
            }

        if xr.enable_stats_api:
            config["api"] = {
                "tag": "xray-api",
                "services": ["StatsService"],
            }
        if routing_rules or merged_balancers:
            # On cascade bridge nodes, IPIfNonMatch forces a synchronous local DNS
            # lookup for every foreign domain before routing to the exit VPS.
            # Using AsIs eliminates that DNS stall while geoip:ru still matches direct-IP flows.
            has_active_cascade = bool(active_isolated_cascades) or (
                cascade.enabled and bool(cascade.outbounds)
            )
            routing_block: dict[str, Any] = {
                "domainStrategy": "AsIs" if has_active_cascade else "IPIfNonMatch",
                "rules": routing_rules,
            }
            if merged_balancers:
                routing_block["balancers"] = merged_balancers
            config["routing"] = routing_block

        rendered = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
        self._atomic_write(self.primary_config_path(), rendered, mode=0o600)
        return {"config.json": rendered}
