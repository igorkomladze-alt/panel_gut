from __future__ import annotations

import base64

from app.db.models import SubscriptionRequest
from app.subscriptions import build_subscription_bundle


def test_build_subscription_bundle_vless_xhttp_vision_and_hysteria2() -> None:
    req = SubscriptionRequest(
        client_name="igor-iphone",
        server_host="test.example.org",
        sub_url="https://test.example.org/sub/tok123",
        vless_uuid="11111111-2222-3333-4444-555555555555",
        vless_port=443,
        reality_public_key="PUBLIC_KEY_SAMPLE",
        reality_short_id="a1b2c3d4",
        reality_sni="www.cloudflare.com",
        vless_transport="xhttp",
        vless_path="/xhttp",
        include_vision_fallback=True,
        hysteria2_password="hy2-secret-pass",
        hysteria2_port=8443,
        hysteria2_port_hopping="20000-20999",
        hysteria2_sni="test.example.org",
        hysteria2_obfs_password="salamander-pass",
    )

    bundle = build_subscription_bundle(req)
    assert len(bundle.uris) == 3
    assert bundle.vless_uri is not None
    assert "type=xhttp" in bundle.vless_uri
    assert bundle.vless_vision_uri is not None
    assert "flow=xtls-rprx-vision" in bundle.vless_vision_uri

    assert bundle.hysteria2_uri is not None
    assert bundle.hysteria2_uri.startswith(
        "hysteria2://igor-iphone:hy2-secret-pass@test.example.org:8443?"
    )
    assert "obfs=salamander" in bundle.hysteria2_uri
    assert "mport=20000-20999" in bundle.hysteria2_uri

    decoded = base64.b64decode(bundle.subscription_base64).decode("utf-8")
    assert decoded.splitlines() == bundle.uris


def test_self_steal_order_xhttp_first_firefox_fp_and_keenetic_exports() -> None:
    import json
    import yaml

    req = SubscriptionRequest(
        client_name="igor-keenetic",
        server_host="edge.example.org",
        vless_uuid="11111111-2222-3333-4444-555555555555",
        reality_public_key="PUBLIC_KEY_SAMPLE",
        reality_short_id="a1b2c3d4",
        reality_sni="edge.example.org",
        xhttp_sni="edge.example.org",
        vless_path="/api/v2/sync-abcd1234",
        self_steal_active=True,
        hysteria2_password="hy2-secret-pass",
        hysteria2_port=41234,
        hysteria2_sni="edge.example.org",
        hysteria2_obfs_password="salamander-pass",
        hysteria2_insecure=False,
    )
    bundle = build_subscription_bundle(req)

    # XHTTP over real domain TLS MUST be first, Vision second, Hysteria2 third
    assert len(bundle.uris) == 3
    assert "type=xhttp" in bundle.uris[0]
    assert "security=tls" in bundle.uris[0]
    assert "fp=firefox" in bundle.uris[0]
    assert "mode=auto" in bundle.uris[0]
    assert "flow=xtls-rprx-vision" in bundle.uris[1]
    assert bundle.uris[2].startswith("hysteria2://igor-keenetic:hy2-secret-pass@edge.example.org:41234")

    # XKeen export matches Happ: primary outbound is XHTTP+TLS, secondary is Vision
    xkeen = json.loads(bundle.xkeen_04_outbounds_json)
    primary = xkeen["outbounds"][0]
    assert primary["tag"] == "proxy"
    assert primary["streamSettings"]["network"] == "xhttp"
    assert primary["streamSettings"]["security"] == "tls"
    assert primary["streamSettings"]["xhttpSettings"]["path"] == "/api/v2/sync-abcd1234"
    assert primary["streamSettings"]["tlsSettings"]["fingerprint"] == "firefox"
    assert xkeen["outbounds"][1]["tag"] == "proxy-vision"

    # Mihomo export: XHTTP primary + Hysteria2 uses "user:password" auth!
    mihomo = yaml.safe_load(bundle.mihomo_yaml)
    proxies_by_name = {p["name"]: p for p in mihomo["proxies"]}
    assert proxies_by_name["igor-keenetic-xhttp"]["network"] == "xhttp"
    assert proxies_by_name["igor-keenetic-xhttp"]["xhttp-opts"]["path"] == "/api/v2/sync-abcd1234"
    assert proxies_by_name["igor-keenetic-hy2"]["password"] == "igor-keenetic:hy2-secret-pass"
    assert proxies_by_name["igor-keenetic-hy2"]["skip-cert-verify"] is False


def test_hysteria2_never_emits_insecure_without_pin() -> None:
    import yaml

    req_insecure = SubscriptionRequest(
        client_name="alice",
        server_host="1.2.3.4",
        vless_uuid="11111111-2222-3333-4444-555555555555",
        reality_public_key="PUB",
        hysteria2_password="pw",
        hysteria2_insecure=True,
    )
    bundle = build_subscription_bundle(req_insecure)
    assert bundle.hysteria2_uri is None
    assert all("insecure=1" not in u for u in bundle.uris)
    mihomo = yaml.safe_load(bundle.mihomo_yaml)
    assert all(p["type"] != "hysteria2" for p in mihomo["proxies"])

    # With explicit pinSHA256 for closed testing: emits pinSHA256, never insecure=1
    req_pinned = req_insecure.model_copy(update={"hysteria2_pin_sha256": "AA:BB:CC:DD"})
    bundle_pin = build_subscription_bundle(req_pinned)
    assert bundle_pin.hysteria2_uri is not None
    assert "pinSHA256=" in bundle_pin.hysteria2_uri
    assert "insecure=1" not in bundle_pin.hysteria2_uri


def test_cascade_bridge_uses_xhttp_and_firefox() -> None:
    from app.db.models import CascadeRead
    from app.routing.cascade_builder import LiveExitSpec, build_live_cascade_payload

    cascade = CascadeRead(
        id="c1",
        name="RU->EU",
        entry_server_id="ru1",
        exit_server_id="eu1",
        backup_exit_server_id=None,
        entry_server_name="RU",
        exit_server_name="EU",
        transport="vless_reality",
        mtu=1280,
        failover_enabled=False,
        failover_timeout_sec=15,
        routing_mode="only_selected_via_cascade",
        routing_categories=[],
        custom_cascade_domains=[],
        custom_direct_domains=[],
        enabled=True,
        status="active",
        created_at="2026-12-09T00:00:00Z",
        updated_at="2026-12-09T00:00:00Z",
    )
    payload = build_live_cascade_payload(
        cascade,
        {
            "eu1": LiveExitSpec(
                server_id="eu1",
                server_name="EU",
                host="eu.example.org",
                vless_uuid="11111111-2222-3333-4444-555555555555",
                reality_public_key="PUB",
                reality_short_id="abcd1234",
                reality_sni="eu.example.org",
                self_steal_active=True,
                xhttp_path="/api/v2/sync-1234",
            )
        },
    )
    ob = payload["outbounds"][0]
    assert ob["streamSettings"]["network"] == "tcp"
    assert ob["streamSettings"]["security"] == "reality"
    assert ob["streamSettings"]["realitySettings"]["fingerprint"] == "firefox"
    assert ob["settings"]["vnext"][0]["users"][0]["flow"] == "xtls-rprx-vision"

    # Explicit xhttp fallback keeps firefox fingerprint and expanded xmux pool
    payload_xhttp = build_live_cascade_payload(
        cascade,
        {
            "eu1": LiveExitSpec(
                server_id="eu1",
                server_name="EU",
                host="eu.example.org",
                vless_uuid="11111111-2222-3333-4444-555555555555",
                reality_public_key="PUB",
                reality_short_id="abcd1234",
                reality_sni="eu.example.org",
                self_steal_active=True,
                transport="xhttp",
                xhttp_path="/api/v2/sync-1234",
            )
        },
    )
    ob_x = payload_xhttp["outbounds"][0]
    assert ob_x["streamSettings"]["network"] == "xhttp"
    assert ob_x["streamSettings"]["security"] == "tls"
    assert ob_x["streamSettings"]["tlsSettings"]["fingerprint"] == "firefox"
    assert ob_x["streamSettings"]["xhttpSettings"]["path"] == "/api/v2/sync-1234"
