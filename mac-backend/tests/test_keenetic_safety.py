from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import ClientCreate, KeeneticProfile, KeeneticPushResult, ServerCreate
from app.main import create_app
from app.ssh import keenetic as keenetic_ssh


class _FakeProc:
    def __init__(self, code: int, out: bytes = b"", err: bytes = b"") -> None:
        self.returncode: int | None = None
        self._code = code
        self._out = out
        self._err = err

    async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
        self.returncode = self._code
        return self._out, self._err


def _profile() -> KeeneticProfile:
    return KeeneticProfile(
        ssh_target="keenetic-home",
        port=222,
        configs_dir="/opt/etc/xray/configs",
        restart_command="xkeen -restart",
        auto_backup=True,
    )


def _install_router(monkeypatch: pytest.MonkeyPatch, fail: str) -> list[str]:
    calls: list[str] = []
    writes = {"n": 0}

    async def fake_exec(*cmd: object, **kwargs: object) -> _FakeProc:
        remote = str(cmd[-1])
        calls.append(remote)
        if "mkdir -p" in remote:
            if fail == "backup":
                return _FakeProc(1, b"", b"cp: input/output error")
            if fail == "silent-copy":
                return _FakeProc(0, b"BACKED=04_outbounds.json\n")
            lines = []
            if "04_outbounds.json" in remote:
                lines.append("BACKED=04_outbounds.json")
            if "05_routing.json" in remote:
                lines.append("BACKED=05_routing.json")
            return _FakeProc(0, ("\n".join(lines) + "\n").encode())
        if "HAS_MIHOMO=no" in remote:
            core = "mihomo" if fail == "core" else "xray"
            return _FakeProc(0, f"DIR_OK=yes\nXKEEN=yes\nDISK=\nCORE={core}\n".encode())
        if remote.startswith("cat >"):
            writes["n"] += 1
            if fail in {"second", "xkeen-down"} and writes["n"] == 2:
                return _FakeProc(1, b"", b"write failed")
            return _FakeProc(0)
        if remote == "xkeen -restart":
            if fail == "restart":
                return _FakeProc(3, b"", b"xkeen failed")
            return _FakeProc(0, b"restarted")
        if "RUNNING=" in remote:
            if fail == "xkeen-down":
                return _FakeProc(0, b"RUNNING=no\n")
            return _FakeProc(0, b"RUNNING=yes\n")
        if "cp -p" in remote or remote.startswith("rm -f") or remote.startswith("rm -rf"):
            return _FakeProc(0)
        return _FakeProc(1, b"", b"unexpected")

    monkeypatch.setattr("app.ssh.keenetic.asyncio.create_subprocess_exec", fake_exec)
    return calls


def test_backup_script_does_not_hide_copy_errors() -> None:
    script = keenetic_ssh._backup_remote_script(
        "/opt/etc/xray/configs",
        "/opt/etc/xray/configs/.vpspanel-backup-test",
        ["04_outbounds.json", "05_routing.json"],
    )
    assert "|| true" not in script
    assert script.count("cp -p") == 2
    assert "exit 1" in script


def test_probe_reports_active_core(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_exec(*cmd: object, **kwargs: object) -> _FakeProc:
        return _FakeProc(0, b"DIR_OK=no\nXKEEN=no\nDISK=\nCORE=mihomo\n")

    monkeypatch.setattr("app.ssh.keenetic.asyncio.create_subprocess_exec", fake_exec)
    result = asyncio.run(keenetic_ssh.test_keenetic_connection(_profile()))
    assert result.reachable is True
    assert result.configs_dir_exists is False
    assert result.xkeen_installed is False
    assert result.active_core == "mihomo"


def test_second_file_failure_restores_the_first(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_router(monkeypatch, fail="second")
    result = asyncio.run(
        keenetic_ssh.push_xkeen_configs(_profile(), outbounds_json="{}", routing_json="{}")
    )
    assert result.ok is False
    assert result.pushed_files == []
    assert "возвращён" in (result.error or "")
    restore = next(item for item in calls if item.startswith("cp -p"))
    assert "04_outbounds.json" in restore
    assert "05_routing.json" not in restore
    assert sum(item.startswith("cat >") for item in calls) == 2


def test_restart_failure_restores_replaced_files(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_router(monkeypatch, fail="restart")
    result = asyncio.run(
        keenetic_ssh.push_xkeen_configs(_profile(), outbounds_json="{}", routing_json="{}")
    )
    assert result.ok is False
    assert result.pushed_files == []
    restore = [item for item in calls if item.startswith("cp -p")]
    assert restore
    assert "04_outbounds.json" in restore[-1]
    assert "05_routing.json" in restore[-1]


def test_backup_failure_does_not_replace_files(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_router(monkeypatch, fail="backup")
    result = asyncio.run(keenetic_ssh.push_xkeen_configs(_profile(), routing_json="{}"))
    assert result.ok is False
    assert result.pushed_files == []
    assert not any(item.startswith("cat >") for item in calls)


def test_unconfirmed_backup_stops_before_write(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_router(monkeypatch, fail="silent-copy")
    result = asyncio.run(
        keenetic_ssh.push_xkeen_configs(_profile(), outbounds_json="{}", routing_json="{}")
    )
    assert result.ok is False
    assert "не подтвердила" in (result.error or "")
    assert not any(item.startswith("cat >") for item in calls)


def test_repeat_core_check_stops_write_on_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_router(monkeypatch, fail="core")
    result = asyncio.run(
        keenetic_ssh.push_xkeen_configs(_profile(), outbounds_json="{}", routing_json="{}")
    )
    assert result.ok is False
    assert result.pushed_files == []
    assert "не совпадает" in (result.error or "")
    assert any("HAS_MIHOMO=no" in item for item in calls)
    assert not any(item.startswith("cat >") for item in calls)


def test_xkeen_not_running_after_rollback_is_not_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_router(monkeypatch, fail="xkeen-down")
    result = asyncio.run(
        keenetic_ssh.push_xkeen_configs(_profile(), outbounds_json="{}", routing_json="{}")
    )
    assert result.ok is False
    assert result.pushed_files == []
    assert "не запустился" in (result.error or "")
    restore_at = next(i for i, item in enumerate(calls) if item.startswith("cp -p"))
    assert any(item == "xkeen -restart" for item in calls[restore_at + 1 :])
    assert any("RUNNING=" in item for item in calls[restore_at + 1 :])


def test_selected_vps_missing_stops_push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(
        Settings(
            db_path=tmp_path / "keenetic-safety.db",
            ssh_config_path=tmp_path / "ssh_config",
            stats_poll_interval_seconds=0,
        )
    )
    pushed: list[object] = []

    async def fake_push(*args: object, **kwargs: object) -> KeeneticPushResult:
        pushed.append(args)
        return KeeneticPushResult(ok=True, pushed_files=["04_outbounds.json"])

    monkeypatch.setattr("app.main.push_xkeen_configs", fake_push)
    with TestClient(app, base_url="http://127.0.0.1:8797") as client:
        repo = client.app.state.repo
        first = repo.create_server(ServerCreate(name="Первый", ssh_alias="lab-first"))
        repo.create_server(ServerCreate(name="Второй", ssh_alias="lab-second"))
        person = client.app.state.clients_repo.create_client(ClientCreate(name="Домашний"))
        saved = client.put(
            "/api/keenetic/profile",
            json={
                "ssh_target": "keenetic-home",
                "port": 222,
                "configs_dir": "/opt/etc/xray/configs",
                "restart_command": "none",
                "auto_backup": True,
            },
        )
        assert saved.status_code == 200
        listed: list[str] = []
        original = repo.list_servers

        def spy() -> list[object]:
            listed.append("list")
            return original()

        repo.list_servers = spy
        missing = client.post(
            "/api/keenetic/push",
            json={
                "client_id": person.id,
                "server_id": "missing-vps",
                "push_outbounds": True,
                "push_routing": False,
            },
        )
        assert missing.status_code == 400
        assert "не найден" in missing.json()["detail"]
        assert pushed == []
        assert listed == []
        assert first.id != "missing-vps"
        body = missing.json()
        assert "sub" not in body["detail"]
        assert "http" not in body["detail"]
