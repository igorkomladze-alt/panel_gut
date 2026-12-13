"""Cloud install failures: unset USER, no tty, and the reported version/port."""

from __future__ import annotations

import base64
import json
import os
import re
import select
import signal
import sqlite3
import stat
import subprocess
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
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


def test_linux_startup_keeps_the_same_private_panel_password(tmp_path: Path) -> None:
    env = {**os.environ, "GUTPANEL_HOME": str(tmp_path), "GUTPANEL_PLATFORM": "linux"}
    script = (
        'source "$1"; gutpanel_prepare_paths; gutpanel_prepare_panel_password; '
        'gutpanel_runtime_exports; test "$VPSPANEL_PANEL_PASSWORD_FILE" = "$PANEL_PASSWORD_FILE"'
    )
    first = _bash(script, env)
    assert first.returncode == 0
    password = tmp_path / "state" / "panel-password"
    assert stat.S_IMODE(password.stat().st_mode) == 0o600
    assert stat.S_IMODE(password.parent.stat().st_mode) == 0o700
    before = password.read_bytes()
    assert len(before.strip()) == 64
    second = _bash(script, env)
    assert second.returncode == 0
    assert password.read_bytes() == before
    assert not first.stdout and not second.stdout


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


RELEASE_COMMANDS = [
    f"{action}-{platform}.sh"
    for action in ("install", "update", "uninstall")
    for platform in ("macos", "vps")
]
RELEASE_TAG = "v" + (ROOT / "VERSION").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("name", ["README.md", "README.en.md"])
def test_readme_commands_require_a_successful_download(tmp_path: Path, name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    snippets = re.findall(r"^```bash\n(.*?)^```", text, flags=re.MULTILINE | re.DOTALL)
    assert len(snippets) == len(RELEASE_COMMANDS)
    assert "raw/main/scripts/" not in text
    fake_curl = tmp_path / "curl"
    fake_curl.write_text(
        """#!/bin/sh
[ "$1" = "-fsSL" ] && [ "$3" = "-o" ] || exit 2
printf '%s\\n' 'echo script-ran' 'exit 47' > "$4"
exit "$GUTPANEL_TEST_CURL_STATUS"
""",
        encoding="utf-8",
    )
    fake_curl.chmod(0o755)
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TMPDIR": str(downloads)}
    for script in RELEASE_COMMANDS:
        snippet, = [code for code in snippets if f"raw/refs/tags/{RELEASE_TAG}/scripts/{script}" in code]
        for curl_status, expected in (("22", 22), ("0", 47)):
            result = subprocess.run(
                ["/bin/bash", "-c", snippet], capture_output=True, text=True, timeout=5,
                env={**env, "GUTPANEL_TEST_CURL_STATUS": curl_status},
            )
            assert result.returncode == expected, result.stderr
            assert ("script-ran" in result.stdout) == (curl_status == "0")
            assert list(downloads.iterdir()) == []


@pytest.mark.parametrize("name", RELEASE_COMMANDS)
def test_piped_command_uses_the_tag_even_when_branches_move(tmp_path: Path, name: str) -> None:
    repo = tmp_path / "source"
    repo.mkdir()
    (repo / "scripts").mkdir()
    script = repo / "scripts" / name

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=GutPanel test", "-c", "user.email=test@example.test",
             "-c", "commit.gpgsign=false", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    git("init", "-b", "main")
    script.write_text(
        'trap \'rm -rf -- "${GUTPANEL_FETCHED_SRC}"\' EXIT\nprintf "from-tag\\n"\n',
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "Tagged release")
    git("tag", RELEASE_TAG)
    script.write_text('printf "from-branch\\n"\n', encoding="utf-8")
    git("commit", "-am", "Branch advances")
    git("branch", RELEASE_TAG)
    git("branch", "v99.0.0")

    fetches = tmp_path / "fetches"
    fetches.mkdir()
    env = {**os.environ, "GUTPANEL_REPO_URL": repo.as_uri(), "TMPDIR": str(fetches)}
    env.pop("GUTPANEL_RELEASE", None)
    wrapper = (ROOT / "scripts" / name).read_text(encoding="utf-8")

    def run(environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash"], input=wrapper, text=True, capture_output=True, env=environment, timeout=15
        )

    launched = run(env)
    assert launched.returncode == 0, launched.stderr
    assert launched.stdout.splitlines()[-1] == "from-tag"
    assert list(fetches.iterdir()) == []

    missing = run({**env, "GUTPANEL_RELEASE": "v99.0.0"})
    assert missing.returncode != 0
    assert "from-branch" not in missing.stdout
    assert list(fetches.iterdir()) == []


_UPDATE_HARNESS = """
source "$1"
gutpanel_source_dir() { printf '%s\\n' "$GUTPANEL_TEST_SOURCE"; }
gutpanel_prefer_installed_tools() { :; }
gutpanel_ensure_tools() { :; }
gutpanel_stop_panel() { :; }
gutpanel_start_panel() { printf 'started:%s\\n' "$(gutpanel_version_of "${APP_DIR}")"; }
gutpanel_wait_health() { [[ "$(gutpanel_version_of "${APP_DIR}")" != "${GUTPANEL_TEST_FAIL_HEALTH:-}" ]]; }
gutpanel_print_access() { :; }
gutpanel_build() {
  if [[ "${GUTPANEL_TEST_WRITE_STATE:-}" == 1 ]]; then
    python3 -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("INSERT INTO records VALUES (2)"); c.commit()' "$DB_PATH"
  fi
}
mv() {
  if [[ "$1" == "${APP_DIR}" && "$2" == "${HOME_DIR}/app.previous" ]]; then
    [[ "${GUTPANEL_TEST_INTERRUPT:-}" != before ]] || kill -KILL "$$"
    command mv "$@" || return 1
    [[ "${GUTPANEL_TEST_INTERRUPT:-}" != after ]] || kill -KILL "$$"
  else
    command mv "$@"
  fi
}
gutpanel_update
"""


@pytest.fixture
def update_installation(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    home = tmp_path / "installed"
    for directory in (home / "app", home / "state", tmp_path / "target"):
        directory.mkdir(parents=True)
    (home / "app" / "VERSION").write_text("0.4.1\n", encoding="utf-8")
    (tmp_path / "target" / "VERSION").write_text("0.4.2\n", encoding="utf-8")
    with sqlite3.connect(home / "state" / "vpspanel.db") as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE records (id INTEGER)")
        db.execute("INSERT INTO records VALUES (1)")
    db.close()
    (home / "state" / "schema.json").write_text('{"schema":0}\n', encoding="utf-8")
    env = {
        **os.environ,
        "GUTPANEL_HOME": str(home),
        "GUTPANEL_PLATFORM": "linux",
        "GUTPANEL_TEST_SOURCE": str(tmp_path / "target"),
    }
    return home, env


@pytest.mark.parametrize("when", ["before", "after"])
def test_interrupted_rename_restores_previous_version_before_retry(
    update_installation: tuple[Path, dict[str, str]], when: str
) -> None:
    home, env = update_installation
    interrupted = _bash(_UPDATE_HARNESS, {**env, "GUTPANEL_TEST_INTERRUPT": when})
    assert interrupted.returncode == -signal.SIGKILL
    assert (home / "state" / "update.lock").is_file()
    assert (home / "app").is_dir() == (when == "before")

    retried = _bash(_UPDATE_HARNESS, env)
    assert retried.returncode == 0, retried.stderr
    assert [line for line in retried.stdout.splitlines() if line.startswith("started:")] == [
        "started:0.4.1", "started:0.4.2"
    ]
    assert not (home / "state" / "update.lock").exists()
    assert not (home / "app.previous").exists()
    with sqlite3.connect(home / "state" / "vpspanel.db") as db:
        assert db.execute("SELECT id FROM records").fetchall() == [(1,)]


def test_failed_new_health_restores_database_and_schema(
    update_installation: tuple[Path, dict[str, str]]
) -> None:
    home, env = update_installation
    failed = _bash(_UPDATE_HARNESS, {
        **env, "GUTPANEL_TEST_FAIL_HEALTH": "0.4.2", "GUTPANEL_TEST_WRITE_STATE": "1",
    })
    assert failed.returncode == 1
    assert "Предыдущая версия и база восстановлены" in failed.stderr
    assert "started:0.4.2\n" in failed.stdout
    assert "started:0.4.1\n" in failed.stdout
    assert (home / "app" / "VERSION").read_text(encoding="utf-8").strip() == "0.4.1"
    assert (home / "state" / "schema.json").read_text(encoding="utf-8").strip() == '{"schema":0}'
    assert not (home / "state" / "update.lock").exists()
    with sqlite3.connect(home / "state" / "vpspanel.db") as db:
        assert db.execute("SELECT id FROM records").fetchall() == [(1,)]


def test_missing_snapshot_keeps_application_and_database_available_for_recovery(
    update_installation: tuple[Path, dict[str, str]]
) -> None:
    home, env = update_installation
    crashed = _bash(_UPDATE_HARNESS, {**env, "GUTPANEL_TEST_INTERRUPT": "after"})
    assert crashed.returncode == -signal.SIGKILL
    saved_db = next((home / "backups").glob("*/vpspanel.db"))
    saved_db.unlink()

    retry = _bash(_UPDATE_HARNESS, env)
    assert retry.returncode == 1
    assert "Резервная копия состояния неполная" in retry.stderr
    assert (home / "app.previous" / "VERSION").is_file()
    assert (home / "state" / "update.lock").is_file()
    with sqlite3.connect(home / "state" / "vpspanel.db") as db:
        assert db.execute("SELECT id FROM records").fetchall() == [(1,)]


def test_parallel_lifecycle_action_cannot_enter_locked_installation(
    update_installation: tuple[Path, dict[str, str]]
) -> None:
    _, env = update_installation
    acquire = 'source "$1"; gutpanel_prepare_paths; gutpanel_lock_installation'
    holder = subprocess.Popen(
        ["/bin/bash", "-c", acquire + '; echo locked; IFS= read -r release', "bash", str(COMMON)],
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout is not None
        readable, _, _ = select.select([holder.stdout], [], [], 5)
        assert readable and holder.stdout.readline() == "locked\n"
        locked = _bash(acquire, env)
        assert locked.returncode == 1
        assert "другая операция" in locked.stderr
        assert holder.poll() is None
        _, error = holder.communicate(input="release\n", timeout=5)
        assert holder.returncode == 0, error
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.communicate(timeout=5)

    unlocked = _bash(acquire, env)
    assert unlocked.returncode == 0, unlocked.stderr


_UI_UPDATE_HARNESS = """
source "$1"
gutpanel_source_dir() { printf '%s\\n' "$GUTPANEL_TEST_SOURCE"; }
gutpanel_prefer_installed_tools() { :; }
gutpanel_ensure_tools() { :; }
gutpanel_stop_panel() { :; }
gutpanel_print_access() { :; }
gutpanel_start_panel() {
  gutpanel_prepare_panel_password || return 1
  if [[ "$(gutpanel_version_of "${APP_DIR}")" == 0.4.2 && "$GUTPANEL_TEST_UI" != ok ]]; then
    python3 -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("INSERT INTO records VALUES (2)"); c.commit()' "$DB_PATH"
  fi
}
npm() {
  [[ "$*" != 'ci' ]] || return 0
  [[ "$*" == 'run build' ]] || return 2
  [[ "$GUTPANEL_TEST_UI" != build ]] || return 73
  mkdir -p dist/assets
  if [[ "$GUTPANEL_TEST_UI" != page ]]; then
    printf '%s' '<script type="module" src="/assets/app.js"></script> New GutPanel' > dist/index.html
  fi
  if [[ "$GUTPANEL_TEST_UI" != asset ]]; then
    printf '%s' 'console.log("New GutPanel")' > dist/assets/app.js
  fi
}
uv() { touch "$GUTPANEL_TEST_UV_RAN"; }
gutpanel_update
"""


@pytest.mark.parametrize("case", ["build", "page", "asset", "ok"])
def test_update_checks_authorized_html_and_assets_before_commit(
    update_installation: tuple[Path, dict[str, str]], tmp_path: Path, case: str
) -> None:
    home, env = update_installation
    app = home / "app"
    frontend = app / "mac-frontend" / "dist"
    (frontend / "assets").mkdir(parents=True)
    (frontend / "index.html").write_text(
        '<script type="module" src="/assets/app.js"></script> Old GutPanel', encoding="utf-8"
    )
    (frontend / "assets" / "app.js").write_text('console.log("Old GutPanel")', encoding="utf-8")
    target = Path(env["GUTPANEL_TEST_SOURCE"])
    (target / "mac-frontend").mkdir()
    (target / "mac-backend").mkdir()
    password_file = home / "state" / "panel-password"

    def credentials() -> str:
        password = password_file.read_text(encoding="ascii").strip()
        return "Basic " + base64.b64encode(f"gutpanel:{password}".encode("ascii")).decode("ascii")

    class PanelHTTP(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/api/health":
                version = (app / "VERSION").read_text(encoding="utf-8").strip()
                body = json.dumps({
                    "status": "ok", "service": "vpspanel-mac-backend", "version": version,
                }).encode("utf-8")
                content_type = "application/json"
            else:
                if self.headers.get("Authorization") != credentials():
                    self.send_error(401)
                    return
                assets = {
                    "/": ("index.html", "text/html"),
                    "/assets/app.js": ("assets/app.js", "text/javascript"),
                }
                name, content_type = assets[self.path]
                path = frontend / name
                if not path.is_file():
                    self.send_error(404)
                    return
                body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *args: object) -> None:
            pass

    uv_ran = tmp_path / "uv-ran"
    with ThreadingHTTPServer(("127.0.0.1", 0), PanelHTTP) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            port = server.server_port
            result = _bash(_UI_UPDATE_HARNESS, {
                **env, "GUTPANEL_PORT": str(port), "GUTPANEL_TEST_UI": case,
                "GUTPANEL_TEST_UV_RAN": str(uv_ran),
            })
            assert uv_ran.exists() == (case != "build")
            assert result.returncode == (0 if case == "ok" else 1), result.stderr
            if case in {"page", "asset"}:
                assert "Проверка интерфейса не прошла" in result.stderr
            assert ("Обновление завершено" in result.stdout) == (case == "ok")
            assert not (home / "state" / "update.lock").exists()
            expected = b"New GutPanel" if case == "ok" else b"Old GutPanel"
            for path in ("/", "/assets/app.js"):
                conn = HTTPConnection("127.0.0.1", port, timeout=2)
                try:
                    conn.request("GET", path, headers={"Authorization": credentials()})
                    response = conn.getresponse()
                    assert response.status == 200 and expected in response.read()
                finally:
                    conn.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)

    with sqlite3.connect(home / "state" / "vpspanel.db") as db:
        assert db.execute("SELECT id FROM records").fetchall() == [(1,)]
