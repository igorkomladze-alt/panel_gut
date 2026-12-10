from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.docker_ctl import ContainerStatus, DockerController
from app.drivers.hysteria2 import Hysteria2Driver
from app.drivers.xray import XrayDriver
from app.main import create_agent_app
from app.state import AgentState, ClientRecord
from app.tools import create_backup_tar_gz, restore_backup_tar_gz


def test_ssrf_blocklist_closes_zero_addr_and_ipv6_mapped_and_localhost(tmp_path: Path) -> None:
    docker = DockerController("none")
    state = AgentState(
        clients=[
            ClientRecord(
                id="c1",
                name="alice",
                vless_uuid="11111111-1111-1111-1111-111111111111",
                hysteria2_password="secret",
            )
        ]
    )

    xray_drv = XrayDriver(tmp_path / "data", docker)
    xray_cfg = json.loads(xray_drv.render_configs(state)["config.json"])
    rules = xray_cfg["routing"]["rules"]
    ip_block_rule = next(r for r in rules if r.get("outboundTag") == "block" and "ip" in r)
    for cidr in ("0.0.0.0/8", "127.0.0.0/8", "::/128", "::1/128", "fe80::/10", "fc00::/7", "100.64.0.0/10"):
        assert cidr in ip_block_rule["ip"]
    assert "::ffff:0:0/96" not in ip_block_rule["ip"]
    domain_block_rule = next(r for r in rules if r.get("outboundTag") == "block" and "domain" in r)
    assert "localhost" in domain_block_rule["domain"]

    hy2_drv = Hysteria2Driver(tmp_path / "data", docker)
    hy2_cfg = yaml.safe_load(hy2_drv.render_configs(state)["config.yaml"])
    acl_inline = hy2_cfg["acl"]["inline"]
    for entry in (
        "reject(0.0.0.0/8)",
        "reject(::/128)",
        "reject(fe80::/10)",
        "reject(fc00::/7)",
        "reject(100.64.0.0/10)",
        "reject(localhost)",
        "reject(*.localhost)",
    ):
        assert entry in acl_inline
    assert "reject(::ffff:0:0/96)" not in acl_inline


def test_restore_preserves_local_letsencrypt_accounts_dir(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "letsencrypt" / "live" / "vpn.example.test").mkdir(parents=True)
    (src / "letsencrypt" / "live" / "vpn.example.test" / "fullchain.pem").write_text("cert", encoding="utf-8")
    (src / "state.json").write_text(json.dumps({"clients": []}), encoding="utf-8")
    archive = create_backup_tar_gz(src)

    dst = tmp_path / "dst"
    acme_dir = dst / "letsencrypt" / "accounts" / "acme-v02"
    acme_dir.mkdir(parents=True)
    acme_key = acme_dir / "private_key.json"
    acme_key.write_text('{"kty":"RSA"}', encoding="utf-8")
    (dst / ".agent_token").write_text("tok", encoding="utf-8")

    restored = restore_backup_tar_gz(dst, archive, require_state_json=True)
    assert restored >= 2
    assert acme_key.is_file()
    assert acme_key.read_text(encoding="utf-8") == '{"kty":"RSA"}'
    assert (dst / ".agent_token").read_text(encoding="utf-8") == "tok"


def test_backup_restore_keeps_snapshot_without_docker_and_rolls_back_on_deploy_failure(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    app = create_agent_app(
        AgentSettings(
            data_dir=data_dir,
            host_data_dir=data_dir,
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        # Prepare a valid archive with a distinct client and pre-generated REALITY keys
        src = tmp_path / "backup_src"
        src.mkdir(parents=True)
        st_new = AgentState(clients=[ClientRecord(id="c_new", name="newuser")])
        st_new.stack.xray.keys_generated = True
        st_new.stack.xray.reality_private_key = "priv-test"
        st_new.stack.xray.reality_public_key = "pub-test"
        (src / "state.json").write_text(st_new.model_dump_json(), encoding="utf-8")
        raw = create_backup_tar_gz(src)

        # Without Docker, restore keeps pre-restore snapshot on disk
        res = client.post("/api/backup/restore", content=raw)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["services_applied"] is False
        assert body["snapshot_preserved"] is True
        snapshots = list(data_dir.glob(".pre_restore_*.tar.gz"))
        assert len(snapshots) == 1
        manifest_path = snapshots[0].with_name(snapshots[0].name.removesuffix(".tar.gz") + ".json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["status"] == "files_restored"
        assert manifest["op_id"] == body["restore_id"]

    # Now simulate Docker available, initial state has 'origuser', restore archive has 'brokenuser',
    # and first deploy fails -> automatic rollback must restore 'origuser'
    data_dir2 = tmp_path / "data2"
    app2 = create_agent_app(
        AgentSettings(
            data_dir=data_dir2,
            host_data_dir=data_dir2,
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app2) as client2:
        created = client2.post("/api/clients", json={"name": "origuser"})
        assert created.status_code == 201

        bad_src = tmp_path / "bad_src"
        bad_src.mkdir(parents=True)
        st_bad = AgentState(clients=[ClientRecord(id="c_bad", name="brokenuser")])
        st_bad.stack.xray.keys_generated = True
        st_bad.stack.xray.reality_private_key = "priv-bad"
        st_bad.stack.xray.reality_public_key = "pub-bad"
        (bad_src / "state.json").write_text(st_bad.model_dump_json(), encoding="utf-8")
        bad_raw = create_backup_tar_gz(bad_src)

        deploy_calls: list[int] = []

        def fake_deploy(compose_path: Path, docker: DockerController) -> tuple[bool, str]:
            deploy_calls.append(1)
            if len(deploy_calls) == 1:
                return False, "simulated compose up failure"
            return True, "rollback stack up"

        with (
            patch("app.docker_ctl.DockerController.is_available", return_value=True),
            patch("app.main.deploy_compose_stack", side_effect=fake_deploy),
            patch(
                "app.docker_ctl.DockerController.inspect_container",
                lambda self, name: ContainerStatus(
                    name=name, exists=True, running=True, state="running"
                ),
            ),
        ):
            r = client2.post("/api/backup/restore", content=bad_raw)
            assert r.status_code == 500
            assert "Статус отката (ok)" in r.json()["detail"]

        clients_after = client2.get("/api/clients").json()
        assert [c["name"] for c in clients_after] == ["origuser"]


def test_get_amneziawg_never_restarts_container_and_reports_needs_apply(tmp_path: Path) -> None:
    app = create_agent_app(
        AgentSettings(
            data_dir=tmp_path / "data",
            host_data_dir=tmp_path / "data",
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        cli = client.post("/api/clients", json={"name": "awguser"}).json()
        with app.state.store.transaction() as st:
            st.stack.amneziawg.enabled = True

        with (
            patch("app.docker_ctl.DockerController.is_available", return_value=True),
            patch("app.docker_ctl.DockerController.action") as mock_action,
        ):
            resp = client.get(
                f"/api/clients/{cli['id']}/amneziawg",
                params={"endpoint": "vpn.example.test"},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert "[Interface]" in data["conf"]
            assert data["needs_apply"] is True
            mock_action.assert_not_called()


def test_get_stack_config_does_not_mutate_saved_sni_fields(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    live_dir = data_dir / "letsencrypt" / "live" / "vpn.example.test"
    live_dir.mkdir(parents=True)
    (live_dir / "fullchain.pem").write_text("cert", encoding="utf-8")
    (live_dir / "privkey.pem").write_text("key", encoding="utf-8")

    app = create_agent_app(
        AgentSettings(
            data_dir=data_dir,
            host_data_dir=data_dir,
            docker_binary="__nonexistent__",
            allow_unauthenticated=True,
        )
    )
    with TestClient(app) as client:
        put_res = client.put(
            "/api/stack/config",
            json={
                "gateway": {"domain": "vpn.example.test", "self_steal": True, "reality_sni": "fallback.example.org"},
                "xray": {"reality_sni": "fallback.example.org"},
            },
        )
        assert put_res.status_code == 200

        got = client.get("/api/stack/config").json()
        assert got["gateway"]["self_steal_active"] is True
        assert got["xray"]["reality_sni"] == "fallback.example.org"
        assert got["gateway"]["reality_sni"] == "fallback.example.org"
