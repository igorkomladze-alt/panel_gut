from __future__ import annotations

import base64
import json
from typing import Any

import yaml

from app.db.models import RoutingProfileRead, SubscriptionRequest
from app.routing.catalog import ROUTING_CATEGORIES


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _xhttp_extra_dict(req: SubscriptionRequest) -> dict[str, Any]:
    return {
        "xPaddingBytes": req.xhttp_padding_bytes or "100-1000",
        "xmux": {
            "maxConnections": "2-3",
            "cMaxReuseTimes": "64-128",
            "hMaxRequestTimes": "600-900",
            "hMaxReusableSecs": "1800-3000",
        },
    }


def render_xkeen_04_outbounds(req: SubscriptionRequest) -> str:
    """Render Keenetic XKeen /opt/etc/xray/configs/04_outbounds.json."""
    outbounds: list[dict[str, Any]] = []
    allowed = set(req.enabled_protocols)
    allow_xhttp = "vless_xhttp" in allowed
    allow_vision = "vless_vision" in allowed

    if req.vless_uuid and req.self_steal_active:
        # Primary outbound: VLESS XHTTP over real domain TLS (matches Happ primary profile)
        if allow_xhttp:
            sni = req.xhttp_sni or req.server_host
            outbounds.append(
                {
                    "tag": "proxy",
                    "protocol": "vless",
                    "settings": {
                        "vnext": [
                            {
                                "address": req.server_host,
                                "port": req.vless_port,
                                "users": [
                                    {
                                        "id": req.vless_uuid,
                                        "encryption": "none",
                                    }
                                ],
                            }
                        ]
                    },
                    "streamSettings": {
                        "network": "xhttp",
                        "security": "tls",
                        "tlsSettings": {
                            "serverName": sni,
                            "fingerprint": req.reality_fp,
                            "alpn": ["h2", "http/1.1"],
                        },
                        "xhttpSettings": {
                            "path": req.vless_path or "/xhttp",
                            "mode": req.xhttp_mode or "auto",
                            "extra": _xhttp_extra_dict(req),
                        },
                    },
                }
            )
        # Compatibility outbound: REALITY Vision
        if allow_vision and req.reality_public_key:
            outbounds.append(
                {
                    "tag": "proxy" if not outbounds else "proxy-vision",
                    "protocol": "vless",
                    "settings": {
                        "vnext": [
                            {
                                "address": req.server_host,
                                "port": req.vless_port,
                                "users": [
                                    {
                                        "id": req.vless_uuid,
                                        "encryption": "none",
                                        "flow": "xtls-rprx-vision",
                                    }
                                ],
                            }
                        ]
                    },
                    "streamSettings": {
                        "network": "tcp",
                        "security": "reality",
                        "realitySettings": {
                            "fingerprint": req.reality_fp,
                            "serverName": req.reality_sni,
                            "publicKey": req.reality_public_key,
                            "shortId": req.reality_short_id,
                            "spiderX": "/",
                        },
                    },
                }
            )
    elif req.vless_uuid and req.reality_public_key:
        effective_transport = req.vless_transport
        sni = req.xhttp_sni if effective_transport == "xhttp" else req.reality_sni
        stream_settings: dict[str, Any] = {
            "network": effective_transport,
            "security": "reality",
            "realitySettings": {
                "fingerprint": req.reality_fp,
                "serverName": sni,
                "publicKey": req.reality_public_key,
                "shortId": req.reality_short_id,
                "spiderX": "/",
            },
        }
        user: dict[str, Any] = {
            "id": req.vless_uuid,
            "encryption": "none",
        }
        if effective_transport == "tcp":
            user["flow"] = "xtls-rprx-vision"
        elif effective_transport == "xhttp":
            stream_settings["xhttpSettings"] = {
                "path": req.vless_path or "/xhttp",
                "mode": req.xhttp_mode or "auto",
                "extra": _xhttp_extra_dict(req),
            }
        elif effective_transport == "grpc":
            stream_settings["grpcSettings"] = {
                "serviceName": (req.vless_path or "grpc").lstrip("/") or "grpc"
            }

        outbounds.append(
            {
                "tag": "proxy",
                "protocol": "vless",
                "settings": {
                    "vnext": [
                        {
                            "address": req.server_host,
                            "port": req.vless_port,
                            "users": [user],
                        }
                    ]
                },
                "streamSettings": stream_settings,
            }
        )

    outbounds.extend(
        [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ]
    )

    return json.dumps({"outbounds": outbounds}, indent=2, ensure_ascii=False) + "\n"


def render_xkeen_05_routing(profile: RoutingProfileRead) -> str:
    """Render Keenetic XKeen /opt/etc/xray/configs/05_routing.json for selected split-tunnel mode."""
    selected_domains: list[str] = []
    selected_ips: list[str] = []

    for cat_id in profile.categories:
        cat = ROUTING_CATEGORIES.get(cat_id)
        if not cat or cat.direction_hint != "vpn":
            continue
        selected_domains.extend(cat.geosites)
        selected_domains.extend(f"domain:{d}" for d in cat.domains)
        selected_ips.extend(cat.geoips)

    custom_vpn = [f"domain:{d}" for d in profile.custom_vpn_domains]
    custom_direct = [f"domain:{d}" for d in profile.custom_direct_domains]

    rules: list[dict[str, Any]] = [
        {
            "type": "field",
            "outboundTag": "direct",
            "ip": ["geoip:private"],
        }
    ]

    if custom_direct:
        rules.append(
            {
                "type": "field",
                "outboundTag": "direct",
                "domain": _dedupe(custom_direct),
            }
        )

    if profile.mode == "only_selected_via_vpn":
        vpn_domains = _dedupe(selected_domains + custom_vpn)
        if vpn_domains:
            rules.append(
                {
                    "type": "field",
                    "outboundTag": "proxy",
                    "domain": vpn_domains,
                }
            )
        if selected_ips:
            rules.append(
                {
                    "type": "field",
                    "outboundTag": "proxy",
                    "ip": _dedupe(selected_ips),
                }
            )
        rules.append(
            {
                "type": "field",
                "outboundTag": "direct",
                "network": "tcp,udp",
            }
        )
    else:
        # Mode B: all_except_direct (everything through VPN except RU & private)
        if custom_vpn:
            rules.append(
                {
                    "type": "field",
                    "outboundTag": "proxy",
                    "domain": _dedupe(custom_vpn),
                }
            )
        ru_cat = ROUTING_CATEGORIES["ru-direct"]
        ru_domains = _dedupe(
            ["regexp:\\.(ru|su|xn--p1ai)$"]
            + ru_cat.geosites
            + [f"domain:{d}" for d in ru_cat.domains]
        )
        rules.append(
            {
                "type": "field",
                "outboundTag": "direct",
                "domain": ru_domains,
            }
        )
        rules.append(
            {
                "type": "field",
                "outboundTag": "direct",
                "ip": ["geoip:ru"],
            }
        )
        rules.append(
            {
                "type": "field",
                "outboundTag": "proxy",
                "network": "tcp,udp",
            }
        )

    doc = {
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "rules": rules,
        }
    }
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def _build_mihomo_proxies_for_request(
    req: SubscriptionRequest,
    *,
    name_prefix: str = "",
) -> list[dict[str, Any]]:
    proxies: list[dict[str, Any]] = []
    allowed = set(req.enabled_protocols)
    allow_xhttp = "vless_xhttp" in allowed
    allow_vision = "vless_vision" in allowed
    base = name_prefix or req.client_name

    if req.vless_uuid and req.self_steal_active:
        if allow_xhttp:
            xhttp_name = f"{base}-xhttp"
            sni = req.xhttp_sni or req.server_host
            proxies.append(
                {
                    "name": xhttp_name,
                    "type": "vless",
                    "server": req.server_host,
                    "port": req.vless_port,
                    "uuid": req.vless_uuid,
                    "tls": True,
                    "udp": True,
                    "servername": sni,
                    "client-fingerprint": req.reality_fp,
                    "alpn": ["h2", "http/1.1"],
                    "network": "xhttp",
                    "xhttp-opts": {
                        "path": req.vless_path or "/xhttp",
                        "mode": req.xhttp_mode or "auto",
                    },
                }
            )

        if allow_vision and req.reality_public_key:
            vision_name = f"{base}-vision"
            proxies.append(
                {
                    "name": vision_name,
                    "type": "vless",
                    "server": req.server_host,
                    "port": req.vless_port,
                    "uuid": req.vless_uuid,
                    "tls": True,
                    "udp": True,
                    "flow": "xtls-rprx-vision",
                    "network": "tcp",
                    "servername": req.reality_sni,
                    "client-fingerprint": req.reality_fp,
                    "reality-opts": {
                        "public-key": req.reality_public_key,
                        "short-id": req.reality_short_id,
                    },
                }
            )
    elif req.vless_uuid and req.reality_public_key:
        vless_name = f"{base}-vless"
        sni = req.xhttp_sni if req.vless_transport == "xhttp" else req.reality_sni
        vless_proxy: dict[str, Any] = {
            "name": vless_name,
            "type": "vless",
            "server": req.server_host,
            "port": req.vless_port,
            "uuid": req.vless_uuid,
            "tls": True,
            "udp": True,
            "servername": sni,
            "client-fingerprint": req.reality_fp,
            "reality-opts": {
                "public-key": req.reality_public_key,
                "short-id": req.reality_short_id,
            },
        }
        if req.vless_transport == "tcp":
            vless_proxy["flow"] = "xtls-rprx-vision"
            vless_proxy["network"] = "tcp"
        elif req.vless_transport == "xhttp":
            vless_proxy["network"] = "xhttp"
            vless_proxy["xhttp-opts"] = {
                "path": req.vless_path or "/xhttp",
                "mode": req.xhttp_mode or "auto",
            }
        elif req.vless_transport == "grpc":
            vless_proxy["network"] = "grpc"
            vless_proxy["grpc-opts"] = {
                "grpc-service-name": (req.vless_path or "grpc").lstrip("/") or "grpc",
            }
        else:
            vless_proxy["network"] = req.vless_transport
        proxies.append(vless_proxy)

    if (
        "hysteria2" in set(req.enabled_protocols)
        and req.hysteria2_password
        and (not req.hysteria2_insecure or req.hysteria2_pin_sha256)
    ):
        hy2_name = f"{base}-hy2"
        # Server uses auth.type=userpass ("user:password"), so Mihomo must send "user:password"
        hy2_proxy: dict[str, Any] = {
            "name": hy2_name,
            "type": "hysteria2",
            "server": req.server_host,
            "port": req.hysteria2_port,
            "password": f"{req.client_name}:{req.hysteria2_password}",
            "sni": req.hysteria2_sni or req.server_host,
            "skip-cert-verify": False,
        }
        if req.hysteria2_insecure and req.hysteria2_pin_sha256:
            hy2_proxy["fingerprint"] = req.hysteria2_pin_sha256
        if req.hysteria2_port_hopping:
            hy2_proxy["ports"] = req.hysteria2_port_hopping
        if req.hysteria2_obfs_enabled and req.hysteria2_obfs_password:
            hy2_proxy["obfs"] = "salamander"
            hy2_proxy["obfs-password"] = req.hysteria2_obfs_password
        proxies.append(hy2_proxy)

    return proxies


def _build_mihomo_rules(profile: RoutingProfileRead) -> list[str]:
    rules: list[str] = [
        "IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
        "IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
        "IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
    ]
    for dom in profile.custom_direct_domains:
        rules.append(f"DOMAIN-SUFFIX,{dom},DIRECT")

    if profile.mode == "only_selected_via_vpn":
        for dom in profile.custom_vpn_domains:
            rules.append(f"DOMAIN-SUFFIX,{dom},PROXY")
        for cat_id in profile.categories:
            cat = ROUTING_CATEGORIES.get(cat_id)
            if not cat or cat.direction_hint != "vpn":
                continue
            for dom in cat.domains:
                rules.append(f"DOMAIN-SUFFIX,{dom},PROXY")
        rules.append("MATCH,DIRECT")
    else:
        for dom in profile.custom_vpn_domains:
            rules.append(f"DOMAIN-SUFFIX,{dom},PROXY")
        rules.append("DOMAIN-SUFFIX,ru,DIRECT")
        rules.append("DOMAIN-SUFFIX,su,DIRECT")
        rules.append("DOMAIN-SUFFIX,xn--p1ai,DIRECT")
        rules.append("GEOIP,RU,DIRECT")
        rules.append("MATCH,PROXY")
    return _dedupe(rules)


def render_mihomo_yaml(
    req: SubscriptionRequest,
    profile: RoutingProfileRead,
) -> str:
    """Render Keenetic XKeen Mihomo (Clash Meta) config with auto-update provider + split rules."""
    proxies = _build_mihomo_proxies_for_request(req)
    proxy_names = [str(p["name"]) for p in proxies]

    doc: dict[str, Any] = {
        "mixed-port": 7890,
        "allow-lan": True,
        "mode": "rule",
        "log-level": "warning",
        "proxies": proxies,
    }

    if req.sub_url:
        doc["proxy-providers"] = {
            "vpspanel": {
                "type": "http",
                "url": req.sub_url,
                "interval": 3600,
                "path": "./providers/vpspanel.yaml",
                "health-check": {
                    "enable": True,
                    "url": "https://www.gstatic.com/generate_204",
                    "interval": 300,
                },
            }
        }

    auto_group: dict[str, Any] = {
        "name": "AUTO (Автовыбор)",
        "type": "url-test",
        "url": "https://www.gstatic.com/generate_204",
        "interval": 300,
        "tolerance": 50,
        "proxies": proxy_names or ["DIRECT"],
    }
    if req.sub_url:
        auto_group["use"] = ["vpspanel"]

    select_group: dict[str, Any] = {
        "name": "PROXY",
        "type": "select",
        "proxies": ["AUTO (Автовыбор)", *proxy_names, "DIRECT"],
    }
    if req.sub_url:
        select_group["use"] = ["vpspanel"]

    doc["proxy-groups"] = [select_group, auto_group]
    doc["rules"] = _build_mihomo_rules(profile)

    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def render_mihomo_multi_yaml(
    requests: list[SubscriptionRequest],
    profile: RoutingProfileRead,
) -> str:
    """Render multi-server Mihomo config with automatic fallback (cascade first, direct backup)."""
    if not requests:
        return ""
    if len(requests) == 1:
        return render_mihomo_yaml(requests[0], profile)

    primary = requests[0]
    proxies: list[dict[str, Any]] = []
    cascade_names: list[str] = []
    direct_names: list[str] = []
    seen_names: set[str] = set()

    for idx, req in enumerate(requests):
        label = (req.server_label or req.server_host or f"node-{idx + 1}").strip()
        is_cascade = (req.vless_path or "").startswith("/xh-") or ("каскад" in label.lower())
        built = _build_mihomo_proxies_for_request(req, name_prefix=label)
        for p in built:
            name = str(p["name"])
            if name in seen_names:
                name = f"{name}-{idx + 1}"
                p["name"] = name
            seen_names.add(name)
            proxies.append(p)
            if is_cascade:
                cascade_names.append(name)
            else:
                direct_names.append(name)

    all_names = [str(p["name"]) for p in proxies]
    fallback_order = [*cascade_names, *direct_names] if cascade_names else list(all_names)

    doc: dict[str, Any] = {
        "mixed-port": 7890,
        "allow-lan": True,
        "mode": "rule",
        "log-level": "warning",
        "proxies": proxies,
    }

    if primary.sub_url:
        doc["proxy-providers"] = {
            "vpspanel": {
                "type": "http",
                "url": primary.sub_url,
                "interval": 3600,
                "path": "./providers/vpspanel.yaml",
                "health-check": {
                    "enable": True,
                    "url": "https://www.gstatic.com/generate_204",
                    "interval": 60,
                },
            }
        }

    fallback_group: dict[str, Any] = {
        "name": "FAILOVER (Авто-резерв)",
        "type": "fallback",
        "url": "https://www.gstatic.com/generate_204",
        "interval": 30,
        "proxies": fallback_order or ["DIRECT"],
    }
    if primary.sub_url:
        fallback_group["use"] = ["vpspanel"]

    auto_group: dict[str, Any] = {
        "name": "AUTO (Автовыбор)",
        "type": "url-test",
        "url": "https://www.gstatic.com/generate_204",
        "interval": 300,
        "tolerance": 50,
        "proxies": all_names or ["DIRECT"],
    }
    if primary.sub_url:
        auto_group["use"] = ["vpspanel"]

    select_group: dict[str, Any] = {
        "name": "PROXY",
        "type": "select",
        "proxies": ["FAILOVER (Авто-резерв)", "AUTO (Автовыбор)", *all_names, "DIRECT"],
    }
    if primary.sub_url:
        select_group["use"] = ["vpspanel"]

    doc["proxy-groups"] = [select_group, fallback_group, auto_group]
    doc["rules"] = _build_mihomo_rules(profile)

    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def render_happ_routing(profile: RoutingProfileRead) -> tuple[str, str]:
    """Render compact Happ routing JSON and happ://routing/onadd/<base64> deeplink for fast QR scan."""
    direct_sites: list[str] = ["geosite:private"] + [
        f"domain:{d}" for d in profile.custom_direct_domains
    ]
    direct_ips: list[str] = ["geoip:private"]
    proxy_sites: list[str] = [f"domain:{d}" for d in profile.custom_vpn_domains]
    proxy_ips: list[str] = []

    if profile.mode == "all_except_direct":
        direct_sites.extend(["geosite:category-ru", "regexp:\\.(ru|su|xn--p1ai)$"])
        direct_ips.append("geoip:ru")
        global_proxy = "true"
        name = "GutPanel RU-Direct"
    else:
        for cat_id in profile.categories:
            cat = ROUTING_CATEGORIES.get(cat_id)
            if not cat or cat.direction_hint != "vpn":
                continue
            if cat.geosites:
                proxy_sites.extend(cat.geosites)
            else:
                proxy_sites.extend(f"domain:{d}" for d in cat.domains)
            proxy_ips.extend(cat.geoips)
        global_proxy = "false"
        name = "GutPanel Selected"

    payload: dict[str, Any] = {
        "Name": name,
        "GlobalProxy": global_proxy,
        "RouteOrder": "block-proxy-direct",
        "DomainStrategy": "IPIfNonMatch",
        "DirectSites": _dedupe(direct_sites),
        "DirectIp": _dedupe(direct_ips),
        "ProxySites": _dedupe(proxy_sites),
        "ProxyIp": _dedupe(proxy_ips),
    }
    compact_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    pretty_json = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    b64 = base64.b64encode(compact_json.encode("utf-8")).decode("ascii")
    return pretty_json, f"happ://routing/onadd/{b64}"
