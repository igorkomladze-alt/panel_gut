from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

from app.drivers.xray import XrayDriver
from app.state import AgentState
from app.tools import create_backup_tar_gz, restore_backup_tar_gz


def test_v2_backup_and_restore_with_letsencrypt_symlinks(tmp_path: Path) -> None:
    src = tmp_path / "src_data"
    src.mkdir()
    (src / "state.json").write_text(json.dumps({"stack": {}, "clients": []}), encoding="utf-8")
    (src / ".agent_token").write_text("secret-token", encoding="utf-8")

    # Simulate certbot archive + live symlinks + accounts (must be excluded)
    archive_dir = src / "letsencrypt" / "archive" / "sub.example.test"
    live_dir = src / "letsencrypt" / "live" / "sub.example.test"
    accounts_dir = src / "letsencrypt" / "accounts" / "acme-v02"
    adguard_work = src / "adguard" / "work"
    for d in (archive_dir, live_dir, accounts_dir, adguard_work):
        d.mkdir(parents=True)

    (archive_dir / "fullchain1.pem").write_text("CERT-CHAIN-DATA", encoding="utf-8")
    (archive_dir / "privkey1.pem").write_text("PRIV-KEY-DATA", encoding="utf-8")
    (live_dir / "fullchain.pem").symlink_to("../../archive/sub.example.test/fullchain1.pem")
    (live_dir / "privkey.pem").symlink_to("../../archive/sub.example.test/privkey1.pem")
    (accounts_dir / "private_key.json").write_text("acme-secret", encoding="utf-8")
    (adguard_work / "querylog.json").write_text("dns-log", encoding="utf-8")

    raw = create_backup_tar_gz(src)

    # Verify archive contains no symlinks and excludes secrets/logs
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        names = tar.getnames()
        for m in tar.getmembers():
            assert not m.issym() and not m.islnk()
        assert ".agent_token" not in names
        assert not any(n.startswith("adguard/work") for n in names)
        assert not any(n.startswith("letsencrypt/accounts") for n in names)
        assert "letsencrypt/live/sub.example.test/fullchain.pem" in names

    dst = tmp_path / "dst_data"
    dst.mkdir()
    (dst / ".agent_token").write_text("keep-me", encoding="utf-8")

    restored = restore_backup_tar_gz(dst, raw)
    assert restored >= 3
    assert (dst / ".agent_token").read_text(encoding="utf-8") == "keep-me"
    assert (dst / "letsencrypt" / "live" / "sub.example.test" / "fullchain.pem").read_text(
        encoding="utf-8"
    ) == "CERT-CHAIN-DATA"
    assert (dst / "letsencrypt" / "live" / "sub.example.test" / "privkey.pem").read_text(
        encoding="utf-8"
    ) == "PRIV-KEY-DATA"


def test_v4_xray_cascade_bridge_uuid_is_dedicated_service_client(tmp_path: Path) -> None:
    state = AgentState()
    state.stack.xray.cascade_bridge_uuid = "11111111-2222-3333-4444-555555555555"
    state.clients = []

    driver = XrayDriver(tmp_path, docker=None)  # type: ignore[arg-type]
    rendered = driver.render_configs(state)
    cfg = json.loads(next(iter(rendered.values())))

    inbounds_by_tag = {ib["tag"]: ib for ib in cfg["inbounds"]}
    vision_clients = inbounds_by_tag["vless-vision-in"]["settings"]["clients"]
    xhttp_clients = inbounds_by_tag["vless-xhttp-in"]["settings"]["clients"]

    assert any(
        c["id"] == "11111111-2222-3333-4444-555555555555"
        and c["email"] == "__cascade_bridge__@vpspanel.local"
        for c in vision_clients
    )
    assert any(
        c["id"] == "11111111-2222-3333-4444-555555555555"
        and c["email"] == "__cascade_bridge__@vpspanel.local"
        for c in xhttp_clients
    )


def test_c2_amneziawg_blocks_private_cidrs_and_gateway_cyrillic_title(tmp_path: Path) -> None:
    import base64

    from app.drivers.amneziawg import AmneziaWGDriver
    from app.drivers.gateway import GatewayDriver

    state = AgentState()
    awg = AmneziaWGDriver(tmp_path, docker=None)  # type: ignore[arg-type]
    rendered = awg.render_configs(state)["awg0.conf"]
    for cidr in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"):
        assert f"-d {cidr} -j REJECT" in rendered

    gw = GatewayDriver(tmp_path, docker=None)  # type: ignore[arg-type]
    gw.publish_subscription(
        sub_token="tok_cyrillic_123456",
        base64_payload="dGVzdA==",
        profile_title="GutPanel · Иван",
    )
    snippet = (tmp_path / "gateway" / "subs" / "nginx_snippets" / "tok_cyrillic_123456.conf").read_text(
        encoding="utf-8"
    )
    expected = "base64:" + base64.b64encode("GutPanel · Иван".encode("utf-8")).decode("ascii")
    assert f'add_header Profile-Title "{expected}" always;' in snippet

