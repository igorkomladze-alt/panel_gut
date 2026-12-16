from pathlib import Path
from unittest.mock import MagicMock

from app.drivers.gateway import GatewayDriver
from app.drivers.subpage import render_subscription_page
from app.state import AgentState


def test_publish_subscription_emits_both_sub_and_root_locations_with_subpage(tmp_path: Path) -> None:
    gw = GatewayDriver(tmp_path, MagicMock())
    token = "CustomSubToken_01"

    sub_file = gw.publish_subscription(
        sub_token=token,
        base64_payload="dmxlc3M6Ly90ZXN0",
        userinfo_header="upload=0; download=1024; total=1073741824; expire=1900000000",
        profile_title="Test VPN",
        routing_b64="eyJ0ZXN0IjoxfQ==",
        max_devices=5,
    )

    assert sub_file.is_file()
    subpage_file = tmp_path / "gateway" / "subs" / "_subpage" / "index.html"
    assert subpage_file.is_file()

    snippet_file = tmp_path / "gateway" / "subs" / "nginx_snippets" / f"{token}.conf"
    assert snippet_file.is_file()
    snippet = snippet_file.read_text(encoding="utf-8")

    assert f"location = /sub/{token} {{" in snippet
    assert f"location = /{token} {{" in snippet
    assert snippet.count("access_log off;") == 2
    assert snippet.count("if ($sub_serve_html = 1) {") == 2
    assert snippet.count("rewrite ^ /_subpage/index.html last;") == 2
    assert snippet.count(f"alias /var/www/vpspanel-subs/{token};") == 2
    assert snippet.count('add_header Profile-Title "Test VPN" always;') == 2
    assert snippet.count('add_header Subscription-Userinfo "upload=0; download=1024; total=1073741824; expire=1900000000" always;') == 2
    assert snippet.count('add_header routing "happ://routing/onadd/eyJ0ZXN0IjoxfQ==" always;') == 2
    assert snippet.count('add_header hwid-limit "5" always;') == 2

    # Prune must not remove _subpage/index.html
    removed = gw.prune_subscriptions(allowed_tokens=set())
    assert removed == [token]
    assert subpage_file.is_file()


def test_render_configs_includes_browser_detection_maps_and_internal_subpage(tmp_path: Path) -> None:
    gw = GatewayDriver(tmp_path, MagicMock())
    state = AgentState()
    state.stack.gateway.domain = "node.example.test"
    state.stack.gateway.unified_decoy_domain = "sub.example.test"

    rendered = gw.render_configs(state)
    nginx_conf = rendered["nginx.conf"]

    assert "map $http_accept $sub_wants_html" in nginx_conf
    assert "map $http_user_agent $sub_is_vpn_ua" in nginx_conf
    assert 'map "$arg_format:$sub_wants_html:$sub_is_vpn_ua:$http_user_agent" $sub_serve_html' in nginx_conf
    assert nginx_conf.count("location = /_subpage/index.html {") == 2
    assert nginx_conf.count("internal;") >= 2
    assert (tmp_path / "gateway" / "subs" / "_subpage" / "index.html").is_file()


def test_subscription_page_html_is_self_contained() -> None:
    html = render_subscription_page()
    assert "GutPanel" in html
    assert "data:image/svg+xml;base64," in html
    assert "happ://add/" in html
    assert "flclashx://install-config" in html
    assert "streisand://import/" in html
    assert "?format=raw" in html
    # No external CDN dependencies
    assert "fonts.googleapis.com" not in html
    assert "unpkg.com" not in html
    assert "cdn.jsdelivr.net" not in html
