from __future__ import annotations

import base64
import json
from urllib.parse import quote, urlencode

from app.db.models import RoutingProfileRead, SubscriptionBundle, SubscriptionRequest
from app.routing.exporters import (
    render_happ_routing,
    render_mihomo_multi_yaml,
    render_mihomo_yaml,
    render_xkeen_04_outbounds,
    render_xkeen_05_routing,
)


def _build_xhttp_extra(req: SubscriptionRequest) -> str:
    return json.dumps(
        {
            "xPaddingBytes": req.xhttp_padding_bytes or "100-1000",
            "xmux": {
                "maxConnections": "2-3",
                "cMaxReuseTimes": "64-128",
                "hMaxRequestTimes": "600-900",
                "hMaxReusableSecs": "1800-3000",
            },
        },
        separators=(",", ":"),
    )


def build_vless_reality_uri(
    req: SubscriptionRequest,
    transport_override: str | None = None,
    sni_override: str | None = None,
    suffix_label: str = "VLESS",
) -> str | None:
    if not req.vless_uuid or not req.reality_public_key:
        return None

    if not req.vless_uuid or not req.reality_public_key or req.reality_public_key.startswith("PENDING_"):
        return None
    transport = transport_override or req.vless_transport
    sni = sni_override or (req.xhttp_sni if transport == "xhttp" else req.reality_sni)
    params: dict[str, str] = {
        "encryption": "none",
        "security": "reality",
        "sni": sni,
        "fp": req.reality_fp,
        "pbk": req.reality_public_key,
        "type": transport,
    }
    if req.reality_short_id:
        params["sid"] = req.reality_short_id
    if transport == "tcp":
        params["flow"] = "xtls-rprx-vision"
    elif transport == "xhttp":
        params["path"] = req.vless_path or "/xhttp"
        params["mode"] = req.xhttp_mode or "auto"
        params["extra"] = _build_xhttp_extra(req)
    elif transport == "grpc":
        params["serviceName"] = (req.vless_path or "grpc").lstrip("/") or "grpc"

    query = urlencode(params)
    prefix = f"{req.server_label} " if req.server_label else ""
    label = quote(f"{prefix}{suffix_label}", safe="")
    return f"vless://{req.vless_uuid}@{req.server_host}:{req.vless_port}?{query}#{label}"


def build_vless_xhttp_tls_uri(
    req: SubscriptionRequest,
    suffix_label: str = "VLESS XHTTP",
) -> str | None:
    if not req.vless_uuid:
        return None
    sni = req.xhttp_sni or req.server_host
    params: dict[str, str] = {
        "encryption": "none",
        "security": "tls",
        "sni": sni,
        "fp": req.reality_fp,
        "type": "xhttp",
        "mode": req.xhttp_mode or "auto",
        "path": req.vless_path or "/xhttp",
        "alpn": "h2,http/1.1",
        "extra": _build_xhttp_extra(req),
    }
    query = urlencode(params)
    prefix = f"{req.server_label} " if req.server_label else ""
    label = quote(f"{prefix}{suffix_label}", safe="")
    return f"vless://{req.vless_uuid}@{req.server_host}:{req.vless_port}?{query}#{label}"


def build_hysteria2_uri(req: SubscriptionRequest) -> str | None:
    if not req.hysteria2_password:
        return None

    # Never emit unverified insecure=1 into regular subscriptions:
    # require either a valid domain TLS cert or an explicit pinSHA256 for closed testing.
    if req.hysteria2_insecure and not req.hysteria2_pin_sha256:
        return None

    params: dict[str, str] = {}
    sni = req.hysteria2_sni or req.server_host
    if sni:
        params["sni"] = sni
    if req.hysteria2_obfs_enabled and (req.hysteria2_obfs_password or "").startswith("PENDING_"):
        return None
    if req.hysteria2_obfs_enabled and req.hysteria2_obfs_password:
        params["obfs"] = "salamander"
        params["obfs-password"] = req.hysteria2_obfs_password
    if req.hysteria2_port_hopping:
        params["mport"] = req.hysteria2_port_hopping
    if req.hysteria2_insecure and req.hysteria2_pin_sha256:
        params["pinSHA256"] = req.hysteria2_pin_sha256

    query = urlencode(params)
    user = quote(req.client_name, safe="")
    password = quote(req.hysteria2_password, safe="")
    auth = f"{user}:{password}"
    prefix = f"{req.server_label} " if req.server_label else ""
    label = quote(f"{prefix}Hysteria2", safe="")
    suffix = f"?{query}" if query else ""
    return f"hysteria2://{auth}@{req.server_host}:{req.hysteria2_port}{suffix}#{label}"


def build_userinfo_header(
    up_bytes: int,
    down_bytes: int,
    limit_bytes: int,
    expires_unix: int,
) -> str:
    return f"upload={up_bytes}; download={down_bytes}; total={limit_bytes}; expire={expires_unix}"


def build_subscription_bundle(
    req: SubscriptionRequest,
    routing_profile: RoutingProfileRead | None = None,
) -> SubscriptionBundle:
    allowed = set(req.enabled_protocols)
    allow_xhttp = "vless_xhttp" in allowed
    allow_vision = "vless_vision" in allowed
    allow_hy2 = "hysteria2" in allowed

    if req.self_steal_active:
        # Primary profile: VLESS XHTTP over real domain TLS (HTTP/2);
        # REALITY Vision stays second for compatibility.
        vless_uri = build_vless_xhttp_tls_uri(req, suffix_label="VLESS XHTTP") if allow_xhttp else None
        vless_vision_uri = (
            build_vless_reality_uri(
                req,
                transport_override="tcp",
                sni_override=req.reality_sni,
                suffix_label="VLESS Vision",
            )
            if allow_vision
            else None
        )
        hysteria2_uri = build_hysteria2_uri(req) if allow_hy2 else None
        uris = [u for u in (vless_uri, vless_vision_uri, hysteria2_uri) if u]
    else:
        primary_allowed = (
            allow_xhttp
            if req.vless_transport == "xhttp"
            else (allow_vision if req.vless_transport == "tcp" else (allow_xhttp or allow_vision))
        )
        vless_uri = (
            build_vless_reality_uri(
                req,
                transport_override=req.vless_transport,
                sni_override=req.xhttp_sni if req.vless_transport == "xhttp" else req.reality_sni,
                suffix_label=f"VLESS {req.vless_transport.upper()}",
            )
            if primary_allowed
            else None
        )
        vless_vision_uri = None
        if allow_vision and req.include_vision_fallback and req.vless_transport != "tcp":
            vless_vision_uri = build_vless_reality_uri(
                req,
                transport_override="tcp",
                sni_override=req.reality_sni,
                suffix_label="VLESS Vision",
            )
        hysteria2_uri = build_hysteria2_uri(req) if allow_hy2 else None
        uris = [u for u in (vless_uri, vless_vision_uri, hysteria2_uri) if u]

    https_proxy_uri: str | None = None
    if req.https_proxy_enabled and req.hysteria2_password:
        user = quote(req.client_name, safe="")
        pwd = quote(req.hysteria2_password, safe="")
        https_proxy_uri = f"https://{user}:{pwd}@{req.server_host}:{req.https_proxy_port}"

    raw_payload = "\n".join(uris).encode("utf-8")
    encoded = base64.b64encode(raw_payload).decode("ascii")

    profile = routing_profile or RoutingProfileRead()
    userinfo = build_userinfo_header(
        req.traffic_up_bytes,
        req.traffic_down_bytes,
        req.traffic_limit_bytes,
        req.expires_unix,
    )

    _, happ_routing_deeplink = render_happ_routing(profile)

    return SubscriptionBundle(
        client_name=req.client_name,
        sub_url=req.sub_url,
        included_servers=[req.server_label or req.server_host],
        uris=uris,
        vless_uri=vless_uri,
        vless_vision_uri=vless_vision_uri,
        hysteria2_uri=hysteria2_uri,
        https_proxy_uri=https_proxy_uri,
        subscription_base64=encoded,
        subscription_userinfo_header=userinfo,
        xkeen_04_outbounds_json=render_xkeen_04_outbounds(req),
        xkeen_05_routing_json=render_xkeen_05_routing(profile),
        mihomo_yaml=render_mihomo_yaml(req, profile),
        happ_routing_deeplink=happ_routing_deeplink,
        happ_import_hint="Вставьте автообновляемую ссылку или отсканируйте QR в Happ (Add from Clipboard / QR).",
        hiddify_import_hint="Импортируйте автообновляемую ссылку или base64-подписку в Hiddify (Новый профиль → из буфера / QR).",
    )


def build_multi_server_subscription_bundle(
    requests: list[SubscriptionRequest],
    routing_profile: RoutingProfileRead | None = None,
) -> SubscriptionBundle:
    """Aggregate URIs from multiple VPS into a single base64 subscription bundle."""
    if not requests:
        raise ValueError("Список серверов для подписки пуст")
    if len(requests) == 1:
        return build_subscription_bundle(requests[0], routing_profile)

    primary = requests[0]
    primary_bundle = build_subscription_bundle(primary, routing_profile)
    all_uris: list[str] = []
    included: list[str] = []
    for req in requests:
        sub_bundle = build_subscription_bundle(req, routing_profile)
        all_uris.extend(sub_bundle.uris)
        included.append(req.server_label or req.server_host)

    encoded = base64.b64encode("\n".join(all_uris).encode("utf-8")).decode("ascii")
    profile = routing_profile or RoutingProfileRead()
    return primary_bundle.model_copy(
        update={
            "included_servers": included,
            "uris": all_uris,
            "subscription_base64": encoded,
            "mihomo_yaml": render_mihomo_multi_yaml(requests, profile),
        }
    )
