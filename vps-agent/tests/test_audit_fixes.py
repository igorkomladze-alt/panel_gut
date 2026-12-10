from __future__ import annotations

import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.docker_ctl import ContainerStatus, DockerController
from app.main import create_agent_app
from app.state import AgentState, ClientRecord
from app.stats import collect_and_accumulate_stats, parse_awg_dump
from app.tools import create_backup_tar_gz, restore_backup_tar_gz


def test_install_sh_rolls_back_when_docker_run_fails(tmp_path: Path) -> None:
    install_sh = Path(__file__).resolve().parent.parent / "install.sh"
    syntax = subprocess.run(["bash", "-n", str(install_sh)], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    # Exercise deploy_with_rollback in isolation with a mocked docker CLI where `docker run`
    # fails for vpspanel-agent:latest and succeeds for vpspanel-agent:rollback.
    lib_path = tmp_path / "install_lib.sh"
    lines = install_sh.read_text(encoding="utf-8").splitlines()
    # Strip trailing `main "$@"` invocation so we can source the functions safely
    stripped = [line for line in lines if not line.strip().startswith("main ")]
    lib_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")

    log_file = tmp_path / "docker_calls.log"
    harness = f"""
set -euo pipefail
source "{lib_path}"
IMAGE_NAME="vpspanel-agent:latest"
ROLLBACK_IMAGE="vpspanel-agent:rollback"
CONTAINER_NAME="vpspanel-agent"
DATA_DIR="{tmp_path}/data"
AGENT_PORT=7777
SCRIPT_DIR="{tmp_path}"
mkdir -p "$DATA_DIR"

docker() {{
    echo "$*" >> "{log_file}"
    if [[ "$1" == "image" && "$2" == "inspect" ]]; then
        return 0
    fi
    if [[ "$1" == "tag" || "$1" == "build" || "$1" == "rm" || "$1" == "logs" ]]; then
        return 0
    fi
    if [[ "$1" == "run" ]]; then
        if [[ "$*" == *"vpspanel-agent:latest"* ]]; then
            return 125
        fi
        return 0
    fi
    return 0
}}

wait_for_health() {{
    return 0
}}

deploy_with_rollback
"""
    res = subprocess.run(["bash", "-c", harness], capture_output=True, text=True)
    # deploy_with_rollback dies with non-zero after successful rollback
    assert res.returncode != 0
    assert "выполнен успешный откат" in (res.stdout + res.stderr)
    calls = log_file.read_text(encoding="utf-8")
    assert "run -d" in calls
    assert "vpspanel-agent:rollback" in calls


def test_backup_restore_cleans_stale_files_preserves_token_and_verifies_services(
    tmp_path: Path, monkeypatch
) -> None:
    src_dir = tmp_path / "src_data"
    src_dir.mkdir()
    (src_dir / "state.json").write_text(AgentState().model_dump_json(), encoding="utf-8")
    (src_dir / "keep.txt").write_text("restored-content", encoding="utf-8")
    archive = create_backup_tar_gz(src_dir)

    dst_dir = tmp_path / "dst_data"
    dst_dir.mkdir()
    (dst_dir / ".agent_token").write_text("live-token-xyz\n", encoding="utf-8")
    (dst_dir / "stale.txt").write_text("should-be-removed", encoding="utf-8")
    (dst_dir / "stale_dir").mkdir()
    (dst_dir / "stale_dir" / "old.conf").write_text("old", encoding="utf-8")

    restored = restore_backup_tar_gz(dst_dir, archive)
    assert restored == 2
    assert (dst_dir / "keep.txt").read_text(encoding="utf-8") == "restored-content"
    assert not (dst_dir / "stale.txt").exists()
    assert not (dst_dir / "stale_dir").exists()
    assert (dst_dir / ".agent_token").read_text(encoding="utf-8") == "live-token-xyz\n"

    # Now test /api/backup/restore service verification via FastAPI TestClient
    app = create_agent_app(
        AgentSettings(
            data_dir=dst_dir,
            host_data_dir=dst_dir,
            api_token="",
            allow_unauthenticated=True,
        )
    )
    docker: DockerController = app.state.docker

    monkeypatch.setattr(docker, "is_available", lambda: True)
    monkeypatch.setattr("app.main.deploy_compose_stack", lambda path, d: (True, "ok"))
    monkeypatch.setattr(
        "app.main.ensure_reality_keys",
        lambda state, d: False,
    )

    # Case 1: containers are NOT running -> must fail with 500, not falsely return ok=True
    monkeypatch.setattr(
        docker,
        "inspect_container",
        lambda name: ContainerStatus(name=name, exists=True, running=False, state="exited"),
    )
    with TestClient(app) as client:
        fail_resp = client.post("/api/backup/restore", content=archive)
        assert fail_resp.status_code == 500
        assert "не подтвердили запуск" in fail_resp.json()["detail"]

    # Case 2: containers ARE running -> returns 200 with services_applied=True
    monkeypatch.setattr(
        docker,
        "inspect_container",
        lambda name: ContainerStatus(name=name, exists=True, running=True, state="running"),
    )
    with TestClient(app) as client:
        ok_resp = client.post("/api/backup/restore", content=archive)
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["ok"] is True
        assert body["services_applied"] is True
        assert "xray" in body["running_services"]


def test_amneziawg_traffic_and_online_are_counted_with_deltas(monkeypatch) -> None:
    now_ts = int(time.time())
    pub_key = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    dump_1 = (
        "priv\tservpub\t51820\toff\n"
        f"{pub_key}\t(none)\t203.0.113.5:51234\t10.90.0.2/32\t{now_ts - 20}\t1000\t5000\t25\n"
    )
    parsed = parse_awg_dump(dump_1)
    assert parsed[pub_key] == (1000, 5000, now_ts - 20)

    state = AgentState()
    state.stack.xray.enabled = False
    state.stack.hysteria2.enabled = False
    state.stack.amneziawg.enabled = True
    state.clients.append(
        ClientRecord(
            id="c-awg",
            name="awg-only-user",
            awg_public_key=pub_key,
            awg_ip="10.90.0.2/32",
            traffic_limit_bytes=10_000,
        )
    )

    dumps = [
        dump_1,
        # Second poll: +600 rx (up), +2500 tx (down)
        "priv\tservpub\t51820\toff\n"
        f"{pub_key}\t(none)\t203.0.113.5:51234\t10.90.0.2/32\t{now_ts - 10}\t1600\t7500\t25\n",
        # Third poll after container restart: counters reset to 200 / 300
        "priv\tservpub\t51820\toff\n"
        f"{pub_key}\t(none)\t203.0.113.5:51234\t10.90.0.2/32\t{now_ts - 5}\t200\t300\t25\n",
    ]
    call_idx = {"i": 0}

    class FakeDocker(DockerController):
        def is_available(self) -> bool:
            return True

        def _run(self, args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
            out = dumps[call_idx["i"]]
            call_idx["i"] += 1
            return subprocess.CompletedProcess(args=args, returncode=0, stdout=out, stderr="")

    docker = FakeDocker()

    stats1, changed1 = collect_and_accumulate_stats(state, docker)
    assert changed1 is True
    assert stats1[0].up_bytes == 1000
    assert stats1[0].down_bytes == 5000
    assert stats1[0].delta_up_bytes == 1000
    assert stats1[0].delta_down_bytes == 5000
    assert stats1[0].online is True

    stats2, changed2 = collect_and_accumulate_stats(state, docker)
    assert changed2 is True
    assert stats2[0].up_bytes == 1600
    assert stats2[0].down_bytes == 7500
    assert stats2[0].delta_up_bytes == 600
    assert stats2[0].delta_down_bytes == 2500

    stats3, changed3 = collect_and_accumulate_stats(state, docker)
    assert changed3 is True
    assert stats3[0].up_bytes == 1800
    assert stats3[0].down_bytes == 7800
    assert stats3[0].delta_up_bytes == 200
    assert stats3[0].delta_down_bytes == 300


def test_agent_fail_closed_without_token_and_handles_non_ascii_token(tmp_path: Path) -> None:
    # Without token and without allow_unauthenticated=True -> 503 on protected endpoints, 200 on /api/health
    app_no_tok = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "no_tok",
            host_data_dir=tmp_path / "no_tok",
            docker_binary="__nonexistent__",
            api_token="",
        )
    )
    with TestClient(app_no_tok) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/clients").status_code == 503

    # With valid token configured, non-ASCII token must return 401 (not 500)
    app_tok = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "with_tok",
            host_data_dir=tmp_path / "with_tok",
            docker_binary="__nonexistent__",
            api_token="valid-ascii-token",
        )
    )
    with TestClient(app_tok) as client:
        # Raw latin-1 non-ASCII bytes in header must return 401, not 500
        resp = client.get("/api/clients", headers=[(b"x-agent-token", b"caf\xe9-token")])
        assert resp.status_code == 401


def test_backup_excludes_agent_token_and_restore_requires_state_json(tmp_path: Path) -> None:
    import io
    import tarfile
    import pytest

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "state.json").write_text(AgentState().model_dump_json(), encoding="utf-8")
    (src_dir / ".agent_token").write_text("super-secret-token\n", encoding="utf-8")

    archive = create_backup_tar_gz(src_dir)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        names = tar.getnames()
    assert "state.json" in names
    assert ".agent_token" not in names

    # Archive without state.json must be rejected without wiping existing data
    bad_buf = io.BytesIO()
    with tarfile.open(fileobj=bad_buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(name="random.txt")
        data = b"hello"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    dst_dir = tmp_path / "dst"
    dst_dir.mkdir()
    (dst_dir / "state.json").write_text(AgentState().model_dump_json(), encoding="utf-8")
    (dst_dir / "existing.txt").write_text("keep-me", encoding="utf-8")

    with pytest.raises(ValueError, match="state.json"):
        restore_backup_tar_gz(dst_dir, bad_buf.getvalue())
    assert (dst_dir / "existing.txt").read_text(encoding="utf-8") == "keep-me"


def test_prune_subscriptions_ignores_non_token_files(tmp_path: Path) -> None:
    from app.drivers.gateway import GatewayDriver

    subs_dir = tmp_path / "gateway" / "subs"
    snippets_dir = subs_dir / "nginx_snippets"
    snippets_dir.mkdir(parents=True)

    (subs_dir / "tok_valid_1234").write_text("sub", encoding="utf-8")
    (subs_dir / "tok_stale_1234").write_text("sub", encoding="utf-8")
    (subs_dir / ".gitkeep").write_text("", encoding="utf-8")
    (subs_dir / "README.txt").write_text("do not delete", encoding="utf-8")
    (snippets_dir / "tok_stale_1234.conf").write_text("location {}", encoding="utf-8")
    (snippets_dir / "custom.extra.conf").write_text("# custom", encoding="utf-8")

    drv = GatewayDriver(tmp_path, DockerController("__nonexistent__"))
    removed = drv.prune_subscriptions({"tok_valid_1234"})
    assert removed == ["tok_stale_1234"]
    assert (subs_dir / "tok_valid_1234").is_file()
    assert not (subs_dir / "tok_stale_1234").exists()
    assert (subs_dir / ".gitkeep").is_file()
    assert (subs_dir / "README.txt").is_file()
    assert (snippets_dir / "custom.extra.conf").is_file()


def test_install_sh_preserves_existing_rollback_and_cleans_first_failed_container(tmp_path: Path) -> None:
    install_sh = Path(__file__).resolve().parent.parent / "install.sh"
    syntax = subprocess.run(["bash", "-n", str(install_sh)], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    lib_path = tmp_path / "install_lib2.sh"
    lines = install_sh.read_text(encoding="utf-8").splitlines()
    stripped = [line for line in lines if not line.strip().startswith("main ")]
    lib_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")

    # Case 1: container is NOT running, rollback image already exists -> must NOT overwrite rollback with :latest
    log1 = tmp_path / "docker1.log"
    harness1 = f"""
set -euo pipefail
source "{lib_path}"
IMAGE_NAME="vpspanel-agent:latest"
ROLLBACK_IMAGE="vpspanel-agent:rollback"
CONTAINER_NAME="vpspanel-agent"
DATA_DIR="{tmp_path}/data1"
AGENT_PORT=7777
SCRIPT_DIR="{tmp_path}"
mkdir -p "$DATA_DIR"

docker() {{
    echo "$*" >> "{log1}"
    if [[ "$1" == "inspect" ]]; then
        return 1
    fi
    if [[ "$1" == "image" && "$2" == "inspect" ]]; then
        return 0
    fi
    return 0
}}
wait_for_health() {{ return 0; }}
deploy_with_rollback
"""
    res1 = subprocess.run(["bash", "-c", harness1], capture_output=True, text=True)
    assert res1.returncode == 0, res1.stderr
    calls1 = log1.read_text(encoding="utf-8")
    assert "tag vpspanel-agent:latest vpspanel-agent:rollback" not in calls1

    # Case 2: first install fails healthcheck -> must remove broken container
    log2 = tmp_path / "docker2.log"
    harness2 = f"""
set -euo pipefail
source "{lib_path}"
IMAGE_NAME="vpspanel-agent:latest"
ROLLBACK_IMAGE="vpspanel-agent:rollback"
CONTAINER_NAME="vpspanel-agent"
DATA_DIR="{tmp_path}/data2"
AGENT_PORT=7777
SCRIPT_DIR="{tmp_path}"
mkdir -p "$DATA_DIR"

docker() {{
    echo "$*" >> "{log2}"
    if [[ "$1" == "inspect" || ( "$1" == "image" && "$2" == "inspect" ) ]]; then
        return 1
    fi
    return 0
}}
wait_for_health() {{ return 1; }}
deploy_with_rollback
"""
    res2 = subprocess.run(["bash", "-c", harness2], capture_output=True, text=True)
    assert res2.returncode != 0
    calls2 = log2.read_text(encoding="utf-8")
    assert calls2.count("rm -f vpspanel-agent") >= 2


def test_validation_rejects_at_newlines_and_bad_sni_and_xray_config_is_0600(tmp_path: Path) -> None:
    import os
    import stat
    import pytest
    from pydantic import ValidationError
    from app.drivers.gateway import SUB_TOKEN_RE
    from app.drivers.xray import XrayDriver
    from app.runtime import DOMAIN_RE, NGINX_IMAGE
    from app.state import GatewayConfig, Hysteria2Config, XrayConfig

    assert NGINX_IMAGE == "nginx:1.30.8-alpine"

    # Trailing newline must NOT pass regex validation (\Z instead of $)
    assert DOMAIN_RE.match("example.com\n") is None
    assert SUB_TOKEN_RE.match("tok_valid_1234\n") is None
    with pytest.raises(ValidationError):
        GatewayConfig(domain="bad;domain")
    with pytest.raises(ValidationError):
        XrayConfig(reality_sni="evil.com; id")
    with pytest.raises(ValidationError):
        Hysteria2Config(sni="bad\nsni.com")

    # Xray config.json must be written with 0600 permissions
    drv = XrayDriver(tmp_path, DockerController("__nonexistent__"))
    drv.render_configs(AgentState())
    cfg_path = drv.primary_config_path()
    assert stat.S_IMODE(os.stat(cfg_path).st_mode) == 0o600

    # Client name with '@' and bad AWG endpoint must be rejected with 400
    app = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "api",
            host_data_dir=tmp_path / "api",
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        bad_cli = client.post("/api/clients", json={"name": "alice@evil"})
        assert bad_cli.status_code == 400
        good_cli = client.post("/api/clients", json={"name": "alice-ok"}).json()
        bad_ep = client.get(f"/api/clients/{good_cli['id']}/amneziawg", params={"endpoint": "1.2.3.4\nInjected=1"})
        assert bad_ep.status_code == 400


def test_state_store_transaction_prevents_lost_updates_n12(tmp_path: Path) -> None:
    import threading
    import time
    from app.state import StateStore

    store = StateStore(tmp_path)
    store.load()

    def slow_stats_writer() -> None:
        with store.transaction() as st:
            time.sleep(0.15)
            st.stack.gateway.custom_decoy_html = "stats-touched"

    def fast_client_writer() -> None:
        time.sleep(0.03)
        with store.transaction() as st:
            st.clients.append(ClientRecord(name="concurrent-alice"))

    t1 = threading.Thread(target=slow_stats_writer)
    t2 = threading.Thread(target=fast_client_writer)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    final = store.load()
    assert final.stack.gateway.custom_decoy_html == "stats-touched"
    assert [c.name for c in final.clients] == ["concurrent-alice"]


def test_legacy_state_migration_preserves_awg_15_and_sanitizes_n10_p2(tmp_path: Path) -> None:
    import json
    from app.state import StateStore

    legacy_raw = {
        "stack": {
            "gateway": {"domain": "", "reality_sni": "", "xhttp_sni": "bad sni!"},
            "xray": {"reality_sni": "", "xhttp_sni": "", "utls_fingerprint": "randomized"},
            "hysteria2": {"sni": "", "port_hopping": "invalid"},
            "amneziawg": {"enabled": True, "listen_port": 51820, "s1": 15, "s2": 20},
        },
        "clients": [],
    }
    (tmp_path / "state.json").write_text(json.dumps(legacy_raw), encoding="utf-8")

    st = StateStore(tmp_path).load()
    # P2: Existing pre-3.1 server state without protocol_version stays on 1.5
    assert st.stack.amneziawg.protocol_version == "1.5"
    # N10 & P8: Invalid SNIs & removed uTLS values are safely normalized instead of 500
    assert st.stack.gateway.reality_sni == "www.microsoft.com"
    assert st.stack.gateway.xhttp_sni == "www.apple.com"
    assert st.stack.xray.utls_fingerprint == "firefox"
    assert st.stack.hysteria2.sni == "bing.com"
    assert st.stack.hysteria2.port_hopping == ""


def test_awg_s1_s4_equal_and_no_udp_port_collision_p9() -> None:
    st = AgentState()
    awg = st.stack.amneziawg
    assert awg.protocol_version == "3.1"
    assert awg.s1 == awg.s2 == awg.s3 == awg.s4
    assert awg.s1 >= 15
    assert awg.listen_port != st.stack.hysteria2.listen_port


def test_put_stack_config_persists_awg_header_protection_key_p2(tmp_path: Path) -> None:
    app = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "data",
            host_data_dir=tmp_path / "data",
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        cfg = client.get("/api/stack/config").json()
        cfg["amneziawg"]["protocol_version"] = "3.1"
        cfg["amneziawg"]["header_protection_key"] = ""
        res = client.put("/api/stack/config", json=cfg)
        assert res.status_code == 200
        updated = res.json()
        assert len(updated["amneziawg"]["header_protection_key"]) > 10
        # Verify persisted on disk
        reloaded = client.get("/api/stack/config").json()
        assert reloaded["amneziawg"]["header_protection_key"] == updated["amneziawg"]["header_protection_key"]


def test_selfsigned_pin_sha256_computed_and_block_ru_traffic_p4_p11(tmp_path: Path) -> None:
    import json
    from app.drivers import Hysteria2Driver, XrayDriver
    from app.runtime import ensure_selfsigned_cert, get_cert_pin_sha256

    cert_path, _ = ensure_selfsigned_cert(tmp_path, common_name="example.com")
    pin = get_cert_pin_sha256(cert_path)
    assert len(pin.split(":")) == 32

    state = AgentState()
    state.stack.xray.block_ru_traffic = True
    docker = DockerController("__nonexistent__")

    hy2_drv = Hysteria2Driver(tmp_path, docker)
    assert hy2_drv.details(state)["pin_sha256"] == pin
    hy2_cfg = hy2_drv.render_configs(state)["config.yaml"]
    assert "reject(geoip:ru)" in hy2_cfg

    xr_cfg = json.loads(XrayDriver(tmp_path, docker).render_configs(state)["config.json"])
    rules = xr_cfg["routing"]["rules"]
    assert any(r.get("ip") == ["geoip:ru"] and r.get("outboundTag") == "block" for r in rules)
    assert any(r.get("domain") == ["geosite:category-ru"] and r.get("outboundTag") == "block" for r in rules)


def test_gateway_publish_subscription_emits_happ_routing_onadd_header(tmp_path: Path) -> None:
    from app.drivers.gateway import GatewayDriver

    drv = GatewayDriver(tmp_path, DockerController("__nonexistent__"))
    drv.publish_subscription(
        sub_token="tok_happ_route_123",
        base64_payload="dmxlc3M6Ly90ZXN0",
        routing_b64="eyJOYW1lIjoiVGVzdCJ9",
    )
    snippet = (
        tmp_path / "gateway" / "subs" / "nginx_snippets" / "tok_happ_route_123.conf"
    ).read_text(encoding="utf-8")
    assert 'add_header routing "happ://routing/onadd/eyJOYW1lIjoiVGVzdCJ9" always;' in snippet


def test_put_stack_config_partial_patch_preserves_existing_fields(tmp_path: Path) -> None:
    app = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "data",
            host_data_dir=tmp_path / "data",
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        initial = client.get("/api/stack/config").json()
        initial["gateway"]["domain"] = "vpn.example.test"
        initial["gateway"]["certbot_email"] = "admin@example.test"
        initial["xray"]["reality_private_key"] = "priv_keep_me"
        initial["xray"]["reality_public_key"] = "pub_keep_me"
        initial["xray"]["keys_generated"] = True
        initial["hysteria2"]["listen_port"] = 41234
        initial["amneziawg"]["listen_port"] = 42345
        initial["warp"]["enabled"] = True
        assert client.put("/api/stack/config", json=initial).status_code == 200

        before = client.get("/api/stack/config").json()
        bridge_uuid = "11111111-2222-3333-4444-555555555555"
        patch_res = client.put(
            "/api/stack/config",
            json={"xray": {"cascade_bridge_uuid": bridge_uuid}},
        )
        assert patch_res.status_code == 200
        after = client.get("/api/stack/config").json()

        assert after["xray"]["cascade_bridge_uuid"] == bridge_uuid
        before["xray"]["cascade_bridge_uuid"] = bridge_uuid
        assert after == before


def test_agent_enforces_client_expiry_autonomously_c1(tmp_path: Path) -> None:
    import json
    from datetime import datetime, timedelta, timezone

    app = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "data",
            host_data_dir=tmp_path / "data",
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        future_iso = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        res = client.post(
            "/api/clients/sync",
            json={
                "clients": [
                    {
                        "id": "c_active",
                        "name": "alice",
                        "vless_uuid": "11111111-1111-1111-1111-111111111111",
                        "hysteria2_password": "pw1",
                        "enabled": True,
                        "expires_at": future_iso,
                    }
                ],
                "restart_services": False,
            },
        )
        assert res.status_code == 200
        xray_cfg = json.loads((tmp_path / "data" / "xray" / "config.json").read_text(encoding="utf-8"))
        assert any(
            c["id"] == "11111111-1111-1111-1111-111111111111"
            for c in xray_cfg["inbounds"][0]["settings"]["clients"]
        )

        # Simulate time passing while Mac is offline: mark expires_at in the past on agent store
        with app.state.store.transaction() as st:
            st.clients[0].expires_at = past_iso

        enforce_res = app.state.enforce_client_limits_once()
        assert enforce_res["changed"] is True
        assert enforce_res["active"] == 0
        # Without Docker, configs are written but live restart is not confirmed, so it retries next cycle
        assert enforce_res["applied"] is False
        assert "xray" in enforce_res["failed_services"]

        xray_after = json.loads((tmp_path / "data" / "xray" / "config.json").read_text(encoding="utf-8"))
        assert xray_after["inbounds"][0]["settings"]["clients"] == []
        assert app.state.enforce_client_limits_once()["changed"] is True


def test_agent_filters_clients_by_enabled_protocols_c2(tmp_path: Path) -> None:
    import json

    app = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "data",
            host_data_dir=tmp_path / "data",
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/clients/sync",
            json={
                "clients": [
                    {
                        "id": "hy2_only",
                        "name": "hy2user",
                        "vless_uuid": "22222222-2222-2222-2222-222222222222",
                        "hysteria2_password": "hy2secret",
                        "enabled": True,
                        "enabled_protocols": ["hysteria2"],
                    },
                    {
                        "id": "xhttp_only",
                        "name": "xhttpuser",
                        "vless_uuid": "33333333-3333-3333-3333-333333333333",
                        "hysteria2_password": "nope",
                        "enabled": True,
                        "enabled_protocols": ["vless_xhttp"],
                    },
                ],
                "restart_services": False,
            },
        )
        assert res.status_code == 200

        xray_cfg = json.loads((tmp_path / "data" / "xray" / "config.json").read_text(encoding="utf-8"))
        vision_ids = {c["id"] for c in xray_cfg["inbounds"][0]["settings"]["clients"]}
        xhttp_ids = {c["id"] for c in xray_cfg["inbounds"][1]["settings"]["clients"]}
        assert "22222222-2222-2222-2222-222222222222" not in vision_ids
        assert "22222222-2222-2222-2222-222222222222" not in xhttp_ids
        assert "33333333-3333-3333-3333-333333333333" not in vision_ids
        assert "33333333-3333-3333-3333-333333333333" in xhttp_ids

        hy2_cfg = (tmp_path / "data" / "hysteria2" / "config.yaml").read_text(encoding="utf-8")
        assert "hy2user" in hy2_cfg
        assert "xhttpuser" not in hy2_cfg

        awg_cfg = (tmp_path / "data" / "amneziawg" / "awg0.conf").read_text(encoding="utf-8")
        assert "hy2user" not in awg_cfg
        assert "xhttpuser" not in awg_cfg


def test_install_sh_accepts_only_ubuntu_lts(tmp_path: Path) -> None:
    install_sh = Path(__file__).resolve().parent.parent / "install.sh"
    syntax = subprocess.run(["bash", "-n", str(install_sh)], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    lib_path = tmp_path / "install_lib.sh"
    lines = install_sh.read_text(encoding="utf-8").splitlines()
    stripped = [line for line in lines if not line.strip().startswith("main ")]
    lib_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")
    os_release = tmp_path / "os-release"

    def run(contents: str, allow: str = "") -> subprocess.CompletedProcess[str]:
        os_release.write_text(contents, encoding="utf-8")
        return subprocess.run(
            [
                "bash",
                "-c",
                f'source "{lib_path}"; check_environment',
            ],
            capture_output=True,
            text=True,
            env={
                "PATH": "/usr/bin:/bin",
                "VPSPANEL_OS_RELEASE_FILE": str(os_release),
                "VPSPANEL_ALLOW_UNSUPPORTED_OS": allow,
            },
        )

    debian = run('ID=debian\nVERSION_ID="12"\nPRETTY_NAME="Debian GNU/Linux 12"\n')
    assert debian.returncode != 0
    assert "22.04" in debian.stderr

    allowed = run('ID=debian\nVERSION_ID="12"\nPRETTY_NAME="Debian GNU/Linux 12"\n', allow="1")
    assert allowed.returncode == 0, allowed.stderr

    ubuntu = run('ID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n')
    assert ubuntu.returncode == 0, ubuntu.stderr
