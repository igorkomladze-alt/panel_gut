"""Cloud install failures: unset USER, no tty, and the reported version/port."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]
COMMON = ROOT / "scripts" / "lib" / "common.sh"


def _bash(script: str, env: dict[str, str], *, new_session: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/bash", "-c", script, "bash", str(COMMON)],
        env=env,
        capture_output=True,
        text=True,
        start_new_session=new_session,
        stdin=subprocess.DEVNULL,
        check=False,
    )


def test_install_access_line_without_user_is_success() -> None:
    env = os.environ.copy()
    env.pop("USER", None)
    env.pop("LOGNAME", None)
    proc = _bash(
        'source "$1"; PLATFORM=linux; PORT=18998; gutpanel_print_access',
        env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "unbound variable" not in proc.stderr
    assert "ssh -L 18998:127.0.0.1:18998 " in proc.stdout
    assert "@" in proc.stdout
    login = proc.stdout.strip().splitlines()[-1].split("@", 1)[0].rsplit(" ", 1)[-1]
    assert login


def test_no_terminal_does_not_open_dev_tty() -> None:
    env = os.environ.copy()
    proc = _bash(
        'source "$1"; gutpanel_read_tty || true',
        env,
        new_session=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == ""
    assert "/dev/tty" not in proc.stderr


def test_runtime_exports_use_installed_version_and_port(tmp_path: Path) -> None:
    app = tmp_path / "app"
    app.mkdir()
    (app / "VERSION").write_text("0.3.1\n", encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "GUTPANEL_HOME": str(tmp_path),
            "GUTPANEL_PORT": "18998",
            "GUTPANEL_PLATFORM": "linux",
        }
    )
    proc = _bash(
        'source "$1"; gutpanel_prepare_paths; gutpanel_runtime_exports; printf "%s %s\\n" "$VPSPANEL_PORT" "$VPSPANEL_VERSION"',
        env,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == "18998 0.3.1"


def test_health_reports_installed_version_and_port(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("VPSPANEL_VERSION", "0.3.1")
    settings = Settings(
        port=18998,
        db_path=tmp_path / "vpspanel.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0,
        enable_watchdog=False,
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:18998") as client:
        body = client.get("/api/health").json()
    assert body["version"] == "0.3.1"
    assert body["bind"] == "127.0.0.1:18998"
    assert body["version"] != "0.2.0"
    assert not body["bind"].endswith(":8797")


def test_installer_clones_pinned_release_not_main() -> None:
    for name in ("install-macos.sh", "install-vps.sh"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert 'release="${GUTPANEL_RELEASE:-v0.4.1}"' in text
        assert 'git clone --depth 1 --branch "${release}"' in text
        assert 'git clone --branch "${release}"' in text
        assert "git clone --depth 1 \"${repo}\"" not in text
    for name in ("README.md", "README.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "raw/v0.4.1/scripts/" in text
        assert "raw/main/scripts/" not in text
