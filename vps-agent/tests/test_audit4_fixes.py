from __future__ import annotations

import io
import json
import subprocess
import tarfile
import time as real_time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.docker_ctl import ContainerStatus, DockerController
from app.main import ENFORCE_RETRY_COOLDOWN_SECONDS, create_agent_app
from app.state import AgentState
from app.tools import PRESERVED_STAGING_ROOT_NAME, create_backup_tar_gz, restore_backup_tar_gz


def _archive_names(raw: bytes) -> list[str]:
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        return tar.getnames()


def _root_names(names: list[str]) -> set[str]:
    return {name.split("/", 1)[0] for name in names}


def test_restore_then_backup_then_restore_keeps_excluded_subpaths_out_of_data_dir(tmp_path: Path) -> None:
    """В-1: preserved ACME account / AdGuard work dir must not be copied back into the data dir."""
    src = tmp_path / "src"
    (src / "letsencrypt" / "live" / "vpn.example.test").mkdir(parents=True)
    (src / "letsencrypt" / "live" / "vpn.example.test" / "fullchain.pem").write_text("cert", encoding="utf-8")
    (src / "state.json").write_text(json.dumps({"clients": []}), encoding="utf-8")
    archive = create_backup_tar_gz(src)

    data = tmp_path / "data"
    acme_key = data / "letsencrypt" / "accounts" / "acme-v02" / "private_key.json"
    acme_key.parent.mkdir(parents=True)
    acme_key.write_text('{"kty":"RSA"}', encoding="utf-8")
    work_log = data / "adguard" / "work" / "querylog.json"
    work_log.parent.mkdir(parents=True)
    work_log.write_text("dns-log", encoding="utf-8")
    (data / ".agent_token").write_text("tok", encoding="utf-8")

    assert restore_backup_tar_gz(data, archive) >= 2
    assert acme_key.is_file() and work_log.is_file()
    assert not (data / PRESERVED_STAGING_ROOT_NAME).exists()

    # A backup taken on the restored node must not carry the locally preserved data
    second = create_backup_tar_gz(data)
    names = _archive_names(second)
    assert PRESERVED_STAGING_ROOT_NAME not in _root_names(names)
    assert "letsencrypt/accounts" not in {n.rsplit("/", 1)[0] for n in names}

    # and restoring that backup onto the same node must not collide with anything left behind
    assert restore_backup_tar_gz(data, second) >= 2
    assert acme_key.read_text(encoding="utf-8") == '{"kty":"RSA"}'
    assert work_log.is_file()
    assert not (data / PRESERVED_STAGING_ROOT_NAME).exists()


def test_restore_skips_preserved_subpaths_left_by_older_agents(tmp_path: Path) -> None:
    """Archives made by older agents and leftovers on disk must not leak into backups or the data dir."""
    data = tmp_path / "data"
    leftover = data / PRESERVED_STAGING_ROOT_NAME / "adguard" / "work" / "querylog.json"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("old-log", encoding="utf-8")

    names = _archive_names(create_backup_tar_gz(data))
    assert PRESERVED_STAGING_ROOT_NAME not in _root_names(names)

    payload = json.dumps({"clients": []}).encode("utf-8")
    secret = b"leaked-acme-key"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, blob in (
            ("state.json", payload),
            (f"{PRESERVED_STAGING_ROOT_NAME}/letsencrypt/accounts/acme-v02/private_key.json", secret),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(blob)
            tar.addfile(info, io.BytesIO(blob))

    assert restore_backup_tar_gz(data, buf.getvalue()) == 1
    assert (data / "state.json").is_file()
    assert not (data / PRESERVED_STAGING_ROOT_NAME).exists()


# --- sync / enforcement outcomes (audit 4: C-2 "not applied" without restart, C-3 restart storm) ---

_CLIENT_ALICE: dict[str, Any] = {
    "id": "c_alice",
    "name": "alice",
    "sub_token": "tok_alice_123456",
    "vless_uuid": "11111111-1111-1111-1111-111111111111",
    "hysteria2_password": "pw1",
    "enabled": True,
}


class _DockerFake:
    """Stands in for DockerController: xray/hysteria2 exist, the amneziawg container was never created."""

    def __init__(self) -> None:
        self.restarts: list[str] = []
        self.failing: set[str] = set()
        self.nginx_reloads = 0
        self.nginx_fails = False

    def run(self, args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[:2] == ["exec", "vpspanel-gateway-nginx"] and args[-2:] == ["-s", "reload"]:
            self.nginx_reloads += 1
            if self.nginx_fails:
                return subprocess.CompletedProcess(args=args, returncode=1, stdout="", stderr="reload failed")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    def inspect(self, container_name: str) -> ContainerStatus:
        if container_name == "vpspanel-amneziawg":
            return ContainerStatus(name=container_name, exists=False, running=False, state="missing")
        return ContainerStatus(name=container_name, exists=True, running=True, state="running")

    def action(self, container_name: str, verb: str) -> tuple[bool, str]:
        self.restarts.append(container_name)
        if container_name in self.failing:
            return False, "restart failed"
        return True, f"Контейнер {container_name}: {verb} выполнен"


def _patched_docker(fake: _DockerFake) -> ExitStack:
    stack = ExitStack()
    stack.enter_context(
        patch.multiple(
            DockerController,
            is_available=lambda self: True,
            _run=lambda self, args, timeout=20: fake.run(args),
            inspect_container=lambda self, name: fake.inspect(name),
            action=lambda self, name, verb: fake.action(name, verb),
        )
    )
    # These tests cover sync and reload outcomes. The mount check has its own test.
    stack.enter_context(patch("app.main.mounted_file_matches", return_value=(True, "ok")))
    return stack


_NO_STATS = patch("app.main.collect_and_accumulate_stats", return_value=([], False))


def _settings(tmp_path: Path) -> AgentSettings:
    return AgentSettings(
        data_dir=tmp_path / "data",
        host_data_dir=tmp_path / "data",
        docker_binary="__nonexistent__",
        allow_unauthenticated=True,
    )


def _expire(app: Any) -> None:
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with app.state.store.transaction() as st:
        st.clients[0].expires_at = past_iso


def test_sync_without_restart_is_reported_applied_and_does_not_touch_services(tmp_path: Path) -> None:
    app = create_agent_app(_settings(tmp_path))
    fake = _DockerFake()
    with _patched_docker(fake), _NO_STATS:
        with TestClient(app) as client:
            res = client.post("/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": False})
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["saved"] is True
            assert body["applied"] is True
            assert body["services_applied"] is True
            assert body["restart_requested"] is False
            assert body["restarted"] == []
            assert body["failed_services"] == []
            assert fake.restarts == []


def test_missing_container_is_a_warning_and_does_not_restart_services_every_tick(tmp_path: Path) -> None:
    app = create_agent_app(_settings(tmp_path))
    fake = _DockerFake()
    with _patched_docker(fake), _NO_STATS:
        with TestClient(app) as client:
            body = client.post(
                "/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": True}
            ).json()
            assert body["applied"] is True
            assert body["services_applied"] is True
            assert body["missing_services"] == ["amneziawg"]
            assert body["failed_services"] == []
            assert body["restarted"] == ["xray", "hysteria2"]
            assert len(body["warnings"]) == 1 and "AmneziaWG" in body["warnings"][0]

            # The client expires while the Mac is offline: enforcement still has to go through.
            _expire(app)
            first = app.state.enforce_client_limits_once()
            assert first["changed"] is True and first["applied"] is True
            assert first["restarted"] == ["xray", "hysteria2"]
            assert first["failed_services"] == []

            restarts_so_far = list(fake.restarts)
            for _ in range(3):
                again = app.state.enforce_client_limits_once()
                assert again["changed"] is False
                assert again["applied"] is True
            assert fake.restarts == restarts_so_far


def test_failed_restart_is_retried_after_cooldown_for_the_failed_service_only(tmp_path: Path) -> None:
    clock = SimpleNamespace(now=1_000_000.0)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now, time=real_time.time)
    app = create_agent_app(_settings(tmp_path))
    fake = _DockerFake()
    fake.failing = {"vpspanel-xray"}
    with _patched_docker(fake), _NO_STATS, patch("app.main.time", fake_time):
        with TestClient(app) as client:
            body = client.post(
                "/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": True}
            ).json()
            assert body["applied"] is False
            assert body["failed_services"] == ["xray"]
            assert body["restarted"] == ["hysteria2"]
            assert fake.restarts == ["vpspanel-xray", "vpspanel-hysteria2"]

            # Every tick inside the cooldown leaves the healthy service alone.
            for _ in range(3):
                clock.now += 60.0
                out = app.state.enforce_client_limits_once()
                assert out["changed"] is False and out["cooldown"] is True
            assert fake.restarts == ["vpspanel-xray", "vpspanel-hysteria2"]

            # Once it is over, only the service that failed is restarted.
            clock.now += ENFORCE_RETRY_COOLDOWN_SECONDS
            out = app.state.enforce_client_limits_once()
            assert out["changed"] is True and out["applied"] is False
            assert fake.restarts[-1] == "vpspanel-xray"
            assert len(fake.restarts) == 3

            fake.failing.clear()
            clock.now += ENFORCE_RETRY_COOLDOWN_SECONDS
            out = app.state.enforce_client_limits_once()
            assert out["changed"] is True and out["applied"] is True
            assert out["restarted"] == ["xray"]
            assert len(fake.restarts) == 4

            clock.now += 60.0
            assert app.state.enforce_client_limits_once()["changed"] is False
            assert len(fake.restarts) == 4


def test_new_expiry_is_enforced_immediately_even_inside_the_cooldown(tmp_path: Path) -> None:
    clock = SimpleNamespace(now=1_000_000.0)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now, time=real_time.time)
    app = create_agent_app(_settings(tmp_path))
    fake = _DockerFake()
    fake.failing = {"vpspanel-xray"}
    with _patched_docker(fake), _NO_STATS, patch("app.main.time", fake_time):
        with TestClient(app) as client:
            client.post("/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": True})
            assert app.state.enforce_client_limits_once()["cooldown"] is True

            _expire(app)
            clock.now += 60.0
            out = app.state.enforce_client_limits_once()
            assert out["changed"] is True
            assert "cooldown" not in out
            assert fake.restarts[-2:] == ["vpspanel-xray", "vpspanel-hysteria2"]


def test_sync_without_requested_restart_still_enforces_a_client_that_just_expired(tmp_path: Path) -> None:
    app = create_agent_app(_settings(tmp_path))
    fake = _DockerFake()
    with _patched_docker(fake), _NO_STATS:
        with TestClient(app) as client:
            # Baseline: the panel sees alice as active and asks for no restart.
            client.post("/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": False})
            assert fake.restarts == []

            # Alice expires seconds later; the panel's view lags and it still asks for no restart.
            past_iso = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            lagging = {**_CLIENT_ALICE, "expires_at": past_iso}
            body = client.post(
                "/api/clients/sync", json={"clients": [lagging], "restart_services": False}
            ).json()
            assert body["restart_requested"] is False
            assert body["restart_forced_by_limits"] is True
            assert body["restarted"] == ["xray", "hysteria2"]
            assert body["applied"] is True
            xray_cfg = json.loads((tmp_path / "data" / "xray" / "config.json").read_text(encoding="utf-8"))
            assert all(
                c["id"] != _CLIENT_ALICE["vless_uuid"]
                for inbound in xray_cfg["inbounds"]
                for c in (inbound.get("settings") or {}).get("clients", [])
            )


def test_failed_nginx_reload_after_pruning_is_retried_on_the_next_sync(tmp_path: Path) -> None:
    app = create_agent_app(_settings(tmp_path))
    fake = _DockerFake()
    with _patched_docker(fake), _NO_STATS:
        with TestClient(app) as client:
            assert (
                client.post(
                    "/api/subscriptions/publish",
                    json={"sub_token": "tok_bob_123456", "base64_payload": "dmxlc3M6Ly90ZXN0"},
                ).status_code
                == 200
            )
            reloads_before = fake.nginx_reloads  # publishing already asked NGINX to reload once
            fake.nginx_fails = True
            first = client.post(
                "/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": False}
            ).json()
            assert first["pruned_subscriptions"] == ["tok_bob_123456"]
            assert first["nginx_reloaded"] is False
            assert first["applied"] is False

            # Nothing is left to prune, but NGINX still serves the revoked location until it reloads.
            fake.nginx_fails = False
            second = client.post(
                "/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": False}
            ).json()
            assert second["pruned_subscriptions"] == []
            assert second["nginx_reloaded"] is True
            assert second["applied"] is True
            assert fake.nginx_reloads == reloads_before + 2


def test_enforcement_no_op_response_has_the_same_shape_as_an_apply(tmp_path: Path) -> None:
    app = create_agent_app(_settings(tmp_path))
    with TestClient(app) as client:
        client.post("/api/clients/sync", json={"clients": [_CLIENT_ALICE], "restart_services": False})
        out = app.state.enforce_client_limits_once()
        assert out["changed"] is False
        assert out["applied"] is True
        assert out["failed_services"] == []


def test_restore_keeps_host_local_extra_sni_and_omits_it_from_archives(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "gateway").mkdir(parents=True)
    routes = '[{"name":"ld_nginx","sni":["app.example.test"],"target":"127.0.0.1:8443"}]\n'
    (data / "gateway" / "extra_sni.json").write_text(routes, encoding="utf-8")
    (data / "state.json").write_text(AgentState().model_dump_json(), encoding="utf-8")

    src = tmp_path / "src"
    src.mkdir()
    (src / "state.json").write_text(AgentState().model_dump_json(), encoding="utf-8")
    (src / "marker.txt").write_text("from-archive", encoding="utf-8")
    raw = create_backup_tar_gz(src)
    assert all("extra_sni.json" not in name for name in _archive_names(raw))

    restore_backup_tar_gz(data, raw)
    assert (data / "gateway" / "extra_sni.json").read_text(encoding="utf-8") == routes
    assert (data / "marker.txt").read_text(encoding="utf-8") == "from-archive"


def test_invalid_state_does_not_replace_the_live_tree(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "keep.txt").write_text("live", encoding="utf-8")
    src = tmp_path / "src"
    src.mkdir()
    (src / "state.json").write_text('{"clients": "not-a-list"}', encoding="utf-8")
    raw = create_backup_tar_gz(src)
    try:
        restore_backup_tar_gz(data, raw)
    except ValueError as exc:
        assert "схем" in str(exc)
    else:
        raise AssertionError("invalid state was accepted")
    assert (data / "keep.txt").read_text(encoding="utf-8") == "live"


def test_restore_holds_the_lock_and_reports_a_failed_rollback(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    app = create_agent_app(_settings(tmp_path))
    held: dict[str, bool] = {}
    calls = {"n": 0}

    def fake_restore(data_dir: Path, raw: bytes, *, require_state_json: bool = True) -> int:
        calls["n"] += 1
        held["owned"] = app.state.store._lock._is_owned()
        if calls["n"] == 1:
            raise ValueError("bad archive")
        raise OSError("disk full")

    with patch("app.main.restore_backup_tar_gz", side_effect=fake_restore):
        with TestClient(app) as client:
            res = client.post("/api/backup/restore", content=_tiny_archive())
            assert res.status_code == 400
            detail = res.json()["detail"]
            assert "bad archive" in detail
            assert "disk full" in detail
            assert "сохранён" in detail
    assert held["owned"] is True
    snapshots = list(data_dir.glob(".pre_restore_*.tar.gz"))
    assert len(snapshots) == 1
    manifest_path = snapshots[0].with_name(snapshots[0].name.removesuffix(".tar.gz") + ".json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["status"] == "rollback_failed"


def _tiny_archive() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("state.json")
        payload = AgentState().model_dump_json().encode("utf-8")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()
