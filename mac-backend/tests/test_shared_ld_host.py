from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.ssh.safety import ForbiddenTargetError, assert_ld_operation_allowed, configure_protected_hosts

SHARED_IP = "203.0.113.50"
SHARED_DOMAIN = "shared.example"


def _hosts_file(tmp_path: Path) -> Path:
    path = tmp_path / "protected-hosts.json"
    path.write_text(
        json.dumps(
            {
                "forbidden_ips": [],
                "forbidden_domains": [],
                "forbidden_aliases": [],
                "shared_hosts": [SHARED_IP],
                "shared_project_domains": [SHARED_DOMAIN],
            }
        ),
        encoding="utf-8",
    )
    configure_protected_hosts(path)
    return path


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
            protected_hosts_path=_hosts_file(tmp_path),
        )
    )


def test_uncertain_ssh_resolution_blocks_an_edge_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosts_file(tmp_path)
    monkeypatch.setattr(
        "app.ssh.safety.resolve_ssh_alias_hostname",
        lambda alias, ssh_config_path=None: "",
    )
    with pytest.raises(ForbiddenTargetError, match="ssh -G"):
        assert_ld_operation_allowed(
            "deploy",
            ssh_alias="somewhere",
            host="203.0.113.10",
            ssh_config_path=None,
        )


def test_ld_name_is_refused_on_a_normal_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosts_file(tmp_path)
    monkeypatch.setattr(
        "app.ssh.safety.resolve_ssh_alias_hostname",
        lambda alias, ssh_config_path=None: "203.0.113.10",
    )
    with pytest.raises(ForbiddenTargetError, match="локального списка"):
        assert_ld_operation_allowed(
            "tls",
            ssh_alias="lab",
            host="203.0.113.10",
            requested_name="www.shared.example",
        )


def test_fi_blocks_the_shared_gateway_and_keeps_vpn_sync(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    calls: list[str] = []

    async def fake_request(local_port: int, method: str, path: str, **kwargs):
        calls.append(path)
        return {
            "applied": True,
            "applied_revision": 1,
            "stale": False,
            "failed_services": [],
            "service_results": {"xray": "restarted"},
            "message": "ok",
        }

    with patch(
        "app.ssh.safety.resolve_ssh_alias_hostname",
        lambda alias, ssh_config_path=None: SHARED_IP,
    ):
        with TestClient(app, base_url="http://127.0.0.1:8797") as http:
            srv = http.post(
                "/api/servers",
                json={"name": "Shared", "ssh_alias": "lab-shared", "host": SHARED_IP},
            ).json()
            blocked = http.post(f"/api/servers/{srv['id']}/deploy")
            assert blocked.status_code == 409
            assert "общий шлюз" in blocked.json()["detail"]

            foreign = http.post(
                f"/api/servers/{srv['id']}/tls/issue",
                json={"domain": SHARED_DOMAIN, "email": "a@b.c"},
            )
            assert foreign.status_code == 409
            assert "локального списка" in foreign.json()["detail"]

            with (
                patch.object(app.state.tunnels, "get_local_port", return_value=18111),
                patch.object(app.state.proxy, "request", side_effect=fake_request),
            ):
                synced = http.post(f"/api/servers/{srv['id']}/sync-clients")
                assert synced.status_code == 200, synced.text
                gateway = http.post(
                    f"/api/servers/{srv['id']}/agent/services/gateway/action",
                    json={"action": "restart"},
                )
                assert gateway.status_code == 409
                xray = http.post(
                    f"/api/servers/{srv['id']}/agent/services/xray/action",
                    json={"action": "restart"},
                )
                assert xray.status_code == 200, xray.text

    assert "api/stack/deploy" not in calls
    assert "api/services/xray/action" in calls


def test_fi_bootstrap_updates_only_the_agent_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ssh.bootstrap import PreflightReport

    app = _make_app(tmp_path)
    installed: list[str] = []

    async def fake_preflight(alias: str) -> PreflightReport:
        return PreflightReport(
            ssh_alias=alias,
            reachable=True,
            os_pretty="Ubuntu 24.04",
            virtualization="kvm",
            disk_root="20G",
            docker_version="29.0",
            agent_running=True,
        )

    async def fake_install(alias: str, agent_dir: Path) -> str:
        installed.append(alias)
        return "vps-agent запущен"

    async def forbidden_bbr(alias: str) -> dict[str, str]:
        raise AssertionError("BBR на FI вызываться не должен")

    monkeypatch.setattr("app.main.run_ssh_preflight", fake_preflight)
    monkeypatch.setattr("app.main.install_vps_agent_via_ssh", fake_install)
    monkeypatch.setattr("app.main.enable_bbr_via_ssh", forbidden_bbr)
    monkeypatch.setattr(
        "app.ssh.safety.resolve_ssh_alias_hostname",
        lambda alias, ssh_config_path=None: SHARED_IP,
    )

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post(
            "/api/servers",
            json={"name": "Shared", "ssh_alias": "lab-shared", "host": SHARED_IP},
        ).json()
        report = http.post(
            f"/api/servers/{srv['id']}/bootstrap",
            json={
                "install_agent": True,
                "enable_bbr": True,
                "configure_ufw": False,
                "auto_connect": False,
                "auto_deploy_stack": True,
                "sync_clients": False,
                "issue_tls_domain": "edge.shared.example",
            },
        )
        assert report.status_code == 200, report.text
        steps = {step["id"]: step for step in report.json()["steps"]}

    assert installed == ["lab-shared"]
    assert steps["install_agent"]["status"] == "ok"
    assert steps["bbr"]["status"] == "fail"
    assert steps["deploy_stack"]["status"] == "fail"
    assert "общий шлюз" in steps["deploy_stack"]["detail"]
    assert steps["tls"]["status"] == "fail"
    assert report.json()["ok"] is False


@pytest.mark.parametrize("contents", [None, "{", "{}"])
def test_required_protection_fails_before_opening_database(tmp_path: Path, contents: str | None) -> None:
    path = tmp_path / "protected-hosts.json"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    db = tmp_path / "panel.db"
    with pytest.raises(RuntimeError, match="protected-hosts"):
        create_app(Settings(db_path=db, require_protected_hosts=True))
    assert not db.exists()


def test_required_protection_accepts_valid_profile(tmp_path: Path) -> None:
    create_app(Settings(db_path=tmp_path / "panel.db", protected_hosts_path=_hosts_file(tmp_path),
                        require_protected_hosts=True))
