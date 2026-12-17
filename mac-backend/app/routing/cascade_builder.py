from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.db.models import CascadeRead, ServerRead
from app.routing.catalog import ROUTING_CATEGORIES


@dataclass
class LiveExitSpec:
    server_id: str
    server_name: str
    host: str
    vless_uuid: str
    reality_public_key: str
    reality_short_id: str
    reality_sni: str
    utls_fingerprint: str = "firefox"
    port: int = 443
    transport: str = "tcp"
    xhttp_path: str = "/xhttp"
    xhttp_mode: str = "auto"
    xhttp_padding_bytes: str = "100-1000"
    self_steal_active: bool = False


def _build_vless_reality_outbound(tag: str, spec: LiveExitSpec) -> dict[str, Any]:
    fp = spec.utls_fingerprint or "firefox"
    sni = spec.reality_sni or spec.host

    if spec.transport == "xhttp":
        xhttp_settings: dict[str, Any] = {
            "path": spec.xhttp_path or "/xhttp",
            "mode": spec.xhttp_mode or "auto",
            "extra": {
                "xPaddingBytes": spec.xhttp_padding_bytes or "100-1000",
                "xmux": {
                    "maxConnections": "12-24",
                    "cMaxReuseTimes": "64-128",
                    "hMaxRequestTimes": "600-900",
                    "hMaxReusableSecs": "1800-3000",
                },
            },
        }
        if spec.self_steal_active:
            stream_settings: dict[str, Any] = {
                "network": "xhttp",
                "security": "tls",
                "tlsSettings": {
                    "serverName": sni,
                    "fingerprint": fp,
                    "alpn": ["h2", "http/1.1"],
                },
                "xhttpSettings": xhttp_settings,
            }
        else:
            stream_settings = {
                "network": "xhttp",
                "security": "reality",
                "realitySettings": {
                    "serverName": sni,
                    "fingerprint": fp,
                    "show": False,
                    "publicKey": spec.reality_public_key,
                    "shortId": spec.reality_short_id,
                    "spiderX": "/",
                },
                "xhttpSettings": xhttp_settings,
            }
        return {
            "tag": tag,
            "protocol": "vless",
            "settings": {
                "vnext": [
                    {
                        "address": spec.host,
                        "port": spec.port,
                        "users": [
                            {
                                "id": spec.vless_uuid,
                                "encryption": "none",
                            }
                        ],
                    }
                ]
            },
            "streamSettings": stream_settings,
        }

    return {
        "tag": tag,
        "protocol": "vless",
        "settings": {
            "vnext": [
                {
                    "address": spec.host,
                    "port": spec.port,
                    "users": [
                        {
                            "id": spec.vless_uuid,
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
                "serverName": sni,
                "fingerprint": fp,
                "show": False,
                "publicKey": spec.reality_public_key,
                "shortId": spec.reality_short_id,
                "spiderX": "/",
            },
            "sockopt": {
                "tcpNoDelay": True,
                "tcpKeepAliveInterval": 30,
            },
        },
    }


def _category_domains(cat_id: str) -> list[str]:
    cat = ROUTING_CATEGORIES.get(cat_id)
    if not cat:
        return []
    out: list[str] = []
    out.extend(cat.geosites)
    out.extend(f"domain:{d}" for d in cat.domains)
    return sorted(set(out))


def build_live_cascade_payload(
    cascade: CascadeRead,
    exit_specs: dict[str, LiveExitSpec],
    *,
    isolated_inbound: bool = False,
) -> dict[str, Any]:
    """Build real Xray-core CascadeApplyConfig payload to push to Entry Server (Server 1).

    When isolated_inbound=True, every outbound, balancer, and routing rule is namespaced
    to this cascade's dedicated XHTTP inbound (`cascade-in-<id>` at `/xh-<id>`), allowing
    multiple independent cascades on the same Entry VPS without touching direct traffic.
    """
    if cascade.exit_server_id not in exit_specs:
        raise ValueError(f"Нет параметров подключения к выходному серверу {cascade.exit_server_name}")

    prefix = f"c-{cascade.id[:8]}-" if isolated_inbound else ""
    inbound_tag = f"cascade-in-{cascade.id}" if isolated_inbound else ""
    inbound_path = f"/xh-{cascade.id}" if isolated_inbound else ""

    tag_by_server_id: dict[str, str] = {}
    outbounds: list[dict[str, Any]] = []

    primary_tag = f"{prefix}cascade-exit-primary"
    backup_tag = f"{prefix}cascade-exit-backup"
    balancer_tag = f"{prefix}cascade-failover"

    primary_spec = exit_specs[cascade.exit_server_id]
    tag_by_server_id[cascade.exit_server_id] = primary_tag
    outbounds.append(_build_vless_reality_outbound(primary_tag, primary_spec))

    selector = [primary_tag]
    if cascade.backup_exit_server_id and cascade.backup_exit_server_id in exit_specs:
        backup_spec = exit_specs[cascade.backup_exit_server_id]
        tag_by_server_id[cascade.backup_exit_server_id] = backup_tag
        outbounds.append(_build_vless_reality_outbound(backup_tag, backup_spec))
        selector.append(backup_tag)

    # Additional exit servers used in service_routes (e.g., 3rd VPS for specific services like AI/YouTube)
    for srv_id, spec in exit_specs.items():
        if srv_id in tag_by_server_id:
            continue
        tag = f"{prefix}cascade-exit-{srv_id}"
        tag_by_server_id[srv_id] = tag
        outbounds.append(_build_vless_reality_outbound(tag, spec))

    use_failover = bool(
        cascade.backup_exit_server_id
        and cascade.backup_exit_server_id in exit_specs
        and cascade.failover_enabled
    )
    target_key = "balancerTag" if use_failover else "outboundTag"
    target_val = balancer_tag if use_failover else primary_tag

    rules: list[dict[str, Any]] = []

    if cascade.custom_direct_domains:
        rules.append(
            {
                "type": "field",
                "domain": [f"domain:{d}" for d in cascade.custom_direct_domains],
                "outboundTag": "direct",
            }
        )

    # Per-category routing to specific exit servers (e.g. AI -> Finland, YouTube -> NL)
    for cat_id, target_srv_id in (cascade.service_routes or {}).items():
        outbound_tag = tag_by_server_id.get(target_srv_id)
        if not outbound_tag:
            continue
        doms = _category_domains(cat_id)
        if doms:
            rules.append(
                {
                    "type": "field",
                    "domain": doms,
                    "outboundTag": outbound_tag,
                }
            )

    if cascade.routing_mode == "only_selected_via_cascade":
        domains: list[str] = [f"domain:{d}" for d in cascade.custom_cascade_domains]
        for cat_id in cascade.routing_categories:
            if cat_id in (cascade.service_routes or {}):
                continue
            cat = ROUTING_CATEGORIES.get(cat_id)
            if cat and cat.direction_hint == "vpn":
                domains.extend(cat.geosites)
                domains.extend(f"domain:{d}" for d in cat.domains)
        if domains:
            rules.append({"type": "field", "domain": sorted(set(domains)), target_key: target_val})
        rules.append({"type": "field", "network": "tcp,udp", "outboundTag": "direct"})
    elif cascade.routing_mode == "all_except_ru":
        if cascade.custom_cascade_domains:
            rules.append(
                {
                    "type": "field",
                    "domain": [f"domain:{d}" for d in cascade.custom_cascade_domains],
                    target_key: target_val,
                }
            )
        ru_cat = ROUTING_CATEGORIES.get("ru-direct")
        ru_direct_domains: list[str] = [
            "geosite:category-ru",
            "geosite:yandex",
            "geosite:mailru",
            "geosite:vk",
            "geosite:ozon",
            "geosite:wildberries",
            "geosite:avito",
            "domain:gosuslugi.ru",
            "domain:nalog.ru",
            "domain:sberbank.ru",
            "domain:tbank.ru",
            "domain:tinkoff.ru",
            "domain:vtb.ru",
            "domain:alfabank.ru",
            "domain:yandex.net",
            "domain:yandex.com",
            "domain:yastatic.net",
            "regexp:\\.(ru|su|xn--p1ai)$",
        ]
        if ru_cat:
            ru_direct_domains.extend(ru_cat.geosites)
            ru_direct_domains.extend(f"domain:{d}" for d in ru_cat.domains)
        deduped_ru_domains = list(dict.fromkeys(ru_direct_domains))
        rules.append(
            {
                "type": "field",
                "domain": deduped_ru_domains,
                "outboundTag": "direct",
            }
        )
        rules.append({"type": "field", "ip": ["geoip:ru"], "outboundTag": "direct"})
        rules.append({"type": "field", "network": "tcp,udp", target_key: target_val})
    else:
        rules.append({"type": "field", "network": "tcp,udp", target_key: target_val})

    if isolated_inbound:
        for r in rules:
            r["inboundTag"] = [inbound_tag]

    observatory: dict[str, Any] | None = None
    balancers: list[dict[str, Any]] = []
    if use_failover:
        observatory = {
            "subjectSelector": selector,
            "probeURL": "https://www.gstatic.com/generate_204",
            "probeInterval": f"{cascade.failover_timeout_sec}s",
        }
        balancers = [
            {
                "tag": balancer_tag,
                "selector": selector,
                "strategy": {"type": "leastPing"},
            }
        ]

    return {
        "enabled": True,
        "cascade_id": cascade.id,
        "cascade_name": cascade.name,
        "inbound_tag": inbound_tag,
        "inbound_path": inbound_path,
        "outbounds": outbounds,
        "routing_rules": rules,
        "observatory": observatory,
        "balancers": balancers,
    }


def render_cascade_entry_config(
    cascade: CascadeRead,
    entry_srv: ServerRead | None,
    exit_srv: ServerRead | None,
    backup_srv: ServerRead | None = None,
    extra_servers: dict[str, ServerRead] | None = None,
) -> str:
    """Render ready-to-apply Xray outbound + failover + routing blueprint for Entry Server (Server 1)."""
    all_srvs: dict[str, ServerRead] = dict(extra_servers or {})
    if exit_srv:
        all_srvs[exit_srv.id] = exit_srv
    if backup_srv:
        all_srvs[backup_srv.id] = backup_srv

    specs: dict[str, LiveExitSpec] = {}
    target_ids: list[str] = [cascade.exit_server_id]
    if cascade.backup_exit_server_id:
        target_ids.append(cascade.backup_exit_server_id)
    for sid in (cascade.service_routes or {}).values():
        if sid not in target_ids and sid != cascade.entry_server_id:
            target_ids.append(sid)

    for sid in target_ids:
        srv = all_srvs.get(sid)
        host = (srv.domain or srv.host or srv.ssh_alias) if srv else "EXIT_SERVER_IP"
        name = srv.name if srv else sid
        specs[sid] = LiveExitSpec(
            server_id=sid,
            server_name=name,
            host=host,
            vless_uuid="<ACTIVE_CLIENT_UUID>",
            reality_public_key="<REALITY_PUBLIC_KEY>",
            reality_short_id="<SHORT_ID>",
            reality_sni=host,
        )

    live = build_live_cascade_payload(cascade, specs)
    doc: dict[str, Any] = {
        "meta": {
            "cascade_name": cascade.name,
            "entry_server": entry_srv.name if entry_srv else cascade.entry_server_id,
            "exit_server": exit_srv.name if exit_srv else cascade.exit_server_id,
            "backup_exit_server": backup_srv.name if backup_srv else None,
            "service_routes": cascade.service_routes,
            "transport": cascade.transport,
            "mtu": cascade.mtu,
        },
        "outbounds": [*live["outbounds"], {"tag": "direct", "protocol": "freedom"}],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [
                {"type": "field", "ip": ["geoip:private"], "outboundTag": "direct"},
                *live["routing_rules"],
            ],
            **({"balancers": live["balancers"]} if live["balancers"] else {}),
        },
    }
    if live["observatory"]:
        doc["observatory"] = live["observatory"]

    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
