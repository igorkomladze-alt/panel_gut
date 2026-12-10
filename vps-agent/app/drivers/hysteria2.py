from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

import yaml

from app.drivers.base import ServiceDriver
from app.runtime import get_cert_pin_sha256, has_letsencrypt_cert
from app.state import AgentState


class Hysteria2Driver(ServiceDriver):
    name = "hysteria2"
    title = "Hysteria2 (UDP/QUIC + Salamander)"
    description = "UDP/QUIC с обфускацией Salamander, опциональным Port Hopping и Traffic Stats API."
    container_name = "vpspanel-hysteria2"

    def is_enabled(self, state: AgentState) -> bool:
        return state.stack.hysteria2.enabled

    def primary_config_path(self) -> Path:
        return self.data_dir / "hysteria2" / "config.yaml"

    def details(self, state: AgentState) -> dict[str, Any]:
        hy2 = state.stack.hysteria2
        obfs_enabled = hy2.mode == "salamander_hopping"
        gw_domain = state.stack.gateway.domain.strip()
        has_le = bool(gw_domain and has_letsencrypt_cert(self.data_dir, gw_domain))
        pin_sha256 = "" if has_le else (hy2.pin_sha256 or get_cert_pin_sha256(self.data_dir / "certs" / "selfsigned.crt"))
        return {
            "mode": hy2.mode,
            "listen_port": hy2.listen_port,
            "port_hopping": hy2.port_hopping,
            "port_hopping_active": hy2.port_hopping_active,
            "sni": hy2.sni,
            "insecure": False if has_le else hy2.insecure,
            "pin_sha256": pin_sha256,
            "obfs": "salamander" if obfs_enabled else "none",
            "obfs_enabled": obfs_enabled,
            "salamander_password": hy2.salamander_password if obfs_enabled else "",
            "traffic_stats_listen": hy2.traffic_stats_listen,
            "adguard_dns_enabled": state.stack.adguard.enabled,
        }

    def render_configs(self, state: AgentState) -> dict[str, str]:
        hy2 = state.stack.hysteria2
        userpass = {
            client.name: client.hysteria2_password
            for client in state.clients
            if client.is_protocol_allowed("hysteria2")
        }
        if not userpass:
            userpass = {"_vpspanel_bootstrap": secrets.token_hex(16)}

        gw_domain = state.stack.gateway.domain.strip()
        has_le = bool(gw_domain and has_letsencrypt_cert(self.data_dir, gw_domain))
        if has_le:
            tls_cert = f"/etc/letsencrypt/live/{gw_domain}/fullchain.pem"
            tls_key = f"/etc/letsencrypt/live/{gw_domain}/privkey.pem"
            masquerade_url = "http://127.0.0.1:80"
        else:
            tls_cert = "/etc/vpspanel-certs/selfsigned.crt"
            tls_key = "/etc/vpspanel-certs/selfsigned.key"
            masquerade_url = hy2.masquerade_url

        config: dict[str, Any] = {
            "listen": f":{hy2.listen_port}",
            "tls": {
                "cert": tls_cert,
                "key": tls_key,
            },
            "auth": {
                "type": "userpass",
                "userpass": userpass,
            },
            "acl": {
                "inline": [
                    "reject(0.0.0.0/8)",
                    "reject(127.0.0.0/8)",
                    "reject(::/128)",
                    "reject(::1/128)",
                    "reject(169.254.0.0/16)",
                    "reject(100.64.0.0/10)",
                    "reject(fe80::/10)",
                    "reject(fc00::/7)",
                    "reject(10.0.0.0/8)",
                    "reject(172.16.0.0/12)",
                    "reject(192.168.0.0/16)",
                    "reject(localhost)",
                    "reject(*.localhost)",
                    *(["reject(geoip:ru)"] if state.stack.xray.block_ru_traffic else []),
                ]
            },
            "trafficStats": {
                "listen": hy2.traffic_stats_listen,
                "secret": hy2.traffic_stats_secret,
            },
        }

        if hy2.mode == "salamander_hopping":
            # Salamander mode: UDP packets are scrambled before QUIC, so HTTP/3 masquerade
            # cannot be served to browsers; use high UDP port + Port Hopping instead.
            config["obfs"] = {
                "type": "salamander",
                "salamander": {
                    "password": hy2.salamander_password,
                },
            }
        else:
            # Pure HTTP/3 masquerade mode: no Salamander obfs, valid TLS serves the decoy site over HTTP/3.
            config["masquerade"] = {
                "type": "proxy",
                "proxy": {
                    "url": masquerade_url,
                    "rewriteHost": True,
                },
            }

        if state.stack.adguard.enabled:
            config["resolver"] = {
                "type": "udp",
                "udp": {
                    "addr": f"127.0.0.1:{state.stack.adguard.dns_port}",
                },
            }

        rendered = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
        self._atomic_write(self.primary_config_path(), rendered, mode=0o600)
        return {"config.yaml": rendered}
