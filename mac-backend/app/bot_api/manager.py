from __future__ import annotations

import asyncio
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.bot_api.bot_proxy import BotApiLoopbackProxy
from app.config import Settings
from app.db.repository import ServerRepository, SettingsRepository
from app.ssh.safety import assert_target_allowed

DeploymentMode = Literal["local", "vps"]

_ALIAS_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_REMOTE_BOT_DIR = "/opt/vpspanel/bot"
_REMOTE_CONTAINER = "gutpanel-vpn-bot"
_REMOTE_REVERSE_PORT = 18797


class BotConfigUpdate(BaseModel):
    deployment_mode: DeploymentMode = "local"
    server_id: str | None = None
    bot_token: str | None = None
    admin_tg_ids: str = Field(default="", max_length=256)
    brand_name: str = Field(default="GutVPN", max_length=64)
    support_contact: str = Field(default="", max_length=128)


def _mask_secret(val: str) -> str:
    clean = val.strip()
    if not clean:
        return ""
    if len(clean) >= 12:
        return f"{clean[:6]}••••{clean[-4:]}"
    return "••••"


def _repo_root() -> Path:
    # mac-backend/app/bot_api/manager.py -> repo root
    return Path(__file__).resolve().parent.parent.parent.parent


class BotRuntimeManager:
    """Manages GutPanel Telegram VPN bot in two modes: local Mac process or VPS Docker + reverse SSH tunnel."""

    def __init__(
        self,
        settings: Settings,
        settings_repo: SettingsRepository,
        servers_repo: ServerRepository,
    ) -> None:
        self.settings = settings
        self.settings_repo = settings_repo
        self.servers_repo = servers_repo
        self.bot_src_dir = _repo_root() / "vpn-bot"
        self.log_file = settings.db_path.parent / "vpn-bot.log"

        self._local_proc: subprocess.Popen[str] | None = None
        self._reverse_tunnel_proc: subprocess.Popen[str] | None = None
        self._reverse_tunnel_server_id: str | None = None
        self._bot_proxy: BotApiLoopbackProxy | None = None
        self._log_lines: deque[str] = deque(maxlen=250)
        self._lock = threading.Lock()
        self._started_at: str | None = None
        self._last_error: str | None = None
        self._active_mode: DeploymentMode | None = None
        self._active_server_id: str | None = None
        self._container_running: bool | None = None
        self._container_detail = ""
        self._container_checked_at = 0.0

    def _load_raw_config(self) -> dict[str, Any]:
        saved = self.settings_repo.get_json("vpn_bot_config") or {}
        mode = saved.get("deployment_mode")
        return {
            "deployment_mode": mode if mode in ("local", "vps") else "local",
            "server_id": saved.get("server_id") or None,
            "bot_token": str(saved.get("bot_token") or ""),
            "admin_tg_ids": str(saved.get("admin_tg_ids") or ""),
            "brand_name": str(saved.get("brand_name") or "GutVPN"),
            "support_contact": str(saved.get("support_contact") or ""),
            "desired_running": bool(saved.get("desired_running", False)),
        }

    def _set_desired_running(self, value: bool) -> None:
        cfg = self._load_raw_config()
        cfg["desired_running"] = value
        self.settings_repo.set_json("vpn_bot_config", cfg)

    def save_config(self, payload: BotConfigUpdate) -> dict[str, Any]:
        current = self._load_raw_config()
        next_token = current["bot_token"]
        if payload.bot_token is not None:
            stripped = payload.bot_token.strip()
            if stripped:
                next_token = stripped

        if payload.deployment_mode == "vps" and payload.server_id:
            if not self.servers_repo.get_server(payload.server_id):
                raise ValueError("Выбранный сервер не найден в реестре.")

        updated = {
            "deployment_mode": payload.deployment_mode,
            "server_id": payload.server_id if payload.deployment_mode == "vps" else None,
            "bot_token": next_token,
            "admin_tg_ids": payload.admin_tg_ids.strip(),
            "brand_name": payload.brand_name.strip() or "GutVPN",
            "support_contact": payload.support_contact.strip(),
            "desired_running": current["desired_running"],
        }
        self.settings_repo.set_json("vpn_bot_config", updated)
        return self.get_status()

    def _ensure_panel_bot_api_token(self) -> str:
        if self.settings.bot_api_token.strip():
            return self.settings.bot_api_token.strip()
        saved = self.settings_repo.get_json("bot_api") or {}
        existing = str(saved.get("token") or "").strip()
        if existing:
            return existing
        new_token = f"vps_{secrets.token_hex(20)}"
        self.settings_repo.set_json("bot_api", {"token": new_token})
        return new_token

    def _is_local_running(self) -> bool:
        return self._local_proc is not None and self._local_proc.poll() is None

    def _is_reverse_tunnel_running(self) -> bool:
        return (
            self._reverse_tunnel_proc is not None
            and self._reverse_tunnel_proc.poll() is None
        )

    def _append_log(self, line: str) -> None:
        clean = line.rstrip("\r\n")
        if not clean:
            return
        raw_cfg = self._load_raw_config()
        token = raw_cfg.get("bot_token") or ""
        if token:
            clean = clean.replace(token, "***BOT_TOKEN***")
        with self._lock:
            self._log_lines.append(clean)

    def _stream_local_output(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                self._append_log(line)
        except Exception:
            pass

    def _stop_local_sync(self) -> None:
        proc = self._local_proc
        self._local_proc = None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    def _stop_reverse_tunnel_sync(self) -> None:
        proc = self._reverse_tunnel_proc
        self._reverse_tunnel_proc = None
        self._reverse_tunnel_server_id = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        proxy = self._bot_proxy
        self._bot_proxy = None
        if proxy is not None:
            proxy.stop()

    async def _run_ssh(
        self,
        ssh_alias: str,
        remote_cmd: str,
        *,
        stdin_bytes: bytes | None = None,
        timeout: float = 120.0,
    ) -> tuple[int, str, str]:
        if not _ALIAS_RE.match(ssh_alias):
            raise ValueError(f"Некорректный SSH-алиас: {ssh_alias}")
        cmd = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=15",
            ssh_alias,
            remote_cmd,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out_b, err_b = await asyncio.wait_for(
                proc.communicate(input=stdin_bytes),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError("Превышено время ожидания SSH-команды.")
        return (
            proc.returncode or 0,
            out_b.decode("utf-8", errors="replace"),
            err_b.decode("utf-8", errors="replace"),
        )

    def _build_bot_tarball(self) -> bytes:
        with tempfile.TemporaryFile() as tmp:
            with tarfile.open(fileobj=tmp, mode="w:gz") as tar:
                for rel in ("Dockerfile", "pyproject.toml", "bot"):
                    full = self.bot_src_dir / rel
                    if full.exists():
                        tar.add(full, arcname=rel)
            tmp.seek(0)
            return tmp.read()

    async def start(self, override: BotConfigUpdate | None = None) -> dict[str, Any]:
        if override is not None:
            self.save_config(override)

        cfg = self._load_raw_config()
        bot_token = cfg["bot_token"].strip()
        if not bot_token:
            raise ValueError("Укажите Telegram Bot Token (от @BotFather).")
        if not self.bot_src_dir.is_dir():
            raise RuntimeError(f"Каталог бота не найден: {self.bot_src_dir}")

        panel_token = self._ensure_panel_bot_api_token()
        mode: DeploymentMode = cfg["deployment_mode"]

        # Stop any previous runtime cleanly before starting
        self._stop_local_sync()
        self._stop_reverse_tunnel_sync()
        self._last_error = None

        if mode == "local":
            await self._start_local(cfg, panel_token)
        else:
            await self._start_vps(cfg, panel_token)

        self._set_desired_running(True)
        return self.get_status()

    async def _start_local(self, cfg: dict[str, Any], panel_token: str) -> None:
        uv_bin = shutil.which("uv")
        if not uv_bin:
            for candidate in (
                Path.home() / ".local" / "bin" / "uv",
                Path("/opt/homebrew/bin/uv"),
                Path("/usr/local/bin/uv"),
            ):
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    uv_bin = str(candidate)
                    break
        if uv_bin:
            cmd = [
                uv_bin,
                "run",
                "--project",
                str(self.bot_src_dir),
                "python",
                "-m",
                "bot.main",
            ]
        else:
            py_bin = shutil.which("python3") or "python3"
            cmd = [py_bin, "-m", "bot.main"]

        env = os.environ.copy()
        env.update(
            {
                "GUTBOT_BOT_TOKEN": cfg["bot_token"],
                "GUTBOT_PANEL_API_URL": f"http://{self.settings.host}:{self.settings.port}/api/bot/v1",
                "GUTBOT_PANEL_API_TOKEN": panel_token,
                "GUTBOT_ADMIN_TG_IDS": cfg["admin_tg_ids"],
                "GUTBOT_BRAND_NAME": cfg["brand_name"],
                "GUTBOT_SUPPORT_CONTACT": cfg["support_contact"],
                "PYTHONUNBUFFERED": "1",
            }
        )

        self._append_log("Запуск локального Telegram-бота на Mac...")
        proc = subprocess.Popen(
            cmd,
            cwd=str(self.bot_src_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        self._local_proc = proc
        self._active_mode = "local"
        self._active_server_id = None
        self._started_at = datetime.now(timezone.utc).isoformat()

        t = threading.Thread(
            target=self._stream_local_output,
            args=(proc,),
            daemon=True,
        )
        t.start()

        # Quick startup check to catch immediate crash (e.g. missing deps or invalid token)
        await asyncio.sleep(0.8)
        if proc.poll() is not None:
            tail = " | ".join(list(self._log_lines)[-5:])
            self._last_error = f"Локальный бот завершился с кодом {proc.returncode}: {tail}"
            raise RuntimeError(self._last_error)

    async def _start_vps(self, cfg: dict[str, Any], panel_token: str) -> None:
        server_id = cfg.get("server_id")
        if not server_id:
            raise ValueError("Выберите VPS-сервер для размещения бота.")
        srv = self.servers_repo.get_server(server_id)
        if not srv:
            raise ValueError("Выбранный сервер не найден.")
        if not _ALIAS_RE.match(srv.ssh_alias):
            raise ValueError("Некорректный SSH-алиас сервера.")
        assert_target_allowed(
            ssh_alias=srv.ssh_alias,
            host=srv.host,
            domain=srv.domain,
            ssh_config_path=self.settings.ssh_config_path,
        )

        self._append_log(f"Развёртывание бота на VPS {srv.name} ({srv.ssh_alias})...")

        # 1. Upload vpn-bot tarball to /opt/vpspanel/bot
        tar_bytes = self._build_bot_tarball()
        rc, _, err = await self._run_ssh(
            srv.ssh_alias,
            f"mkdir -p {_REMOTE_BOT_DIR} && chmod 700 {_REMOTE_BOT_DIR} && tar -xzf - -C {_REMOTE_BOT_DIR}",
            stdin_bytes=tar_bytes,
            timeout=60.0,
        )
        if rc != 0:
            self._last_error = f"Не удалось загрузить код бота на VPS: {err.strip()}"
            raise RuntimeError(self._last_error)

        # 2. Write .env with 0600 permissions via stdin
        env_lines = [
            f"GUTBOT_BOT_TOKEN={cfg['bot_token']}",
            f"GUTBOT_PANEL_API_URL=http://127.0.0.1:{_REMOTE_REVERSE_PORT}/api/bot/v1",
            f"GUTBOT_PANEL_API_TOKEN={panel_token}",
            f"GUTBOT_ADMIN_TG_IDS={cfg['admin_tg_ids']}",
            f"GUTBOT_BRAND_NAME={cfg['brand_name']}",
            f"GUTBOT_SUPPORT_CONTACT={cfg['support_contact']}",
        ]
        env_bytes = ("\n".join(env_lines) + "\n").encode("utf-8")
        rc, _, err = await self._run_ssh(
            srv.ssh_alias,
            f"umask 077 && cat > {_REMOTE_BOT_DIR}/.env && chmod 600 {_REMOTE_BOT_DIR}/.env",
            stdin_bytes=env_bytes,
            timeout=30.0,
        )
        if rc != 0:
            self._last_error = f"Не удалось записать .env бота на VPS: {err.strip()}"
            raise RuntimeError(self._last_error)

        # 3. Build image and start container with --network host (reaches reverse tunnel on 127.0.0.1:18797)
        deploy_cmd = (
            f"docker build -t {_REMOTE_CONTAINER}:latest {_REMOTE_BOT_DIR} && "
            f"(docker rm -f {_REMOTE_CONTAINER} >/dev/null 2>&1 || true) && "
            f"docker run -d --name {_REMOTE_CONTAINER} --restart unless-stopped "
            f"--network host --env-file {_REMOTE_BOT_DIR}/.env {_REMOTE_CONTAINER}:latest"
        )
        rc, _, err = await self._run_ssh(srv.ssh_alias, deploy_cmd, timeout=180.0)
        if rc != 0:
            self._last_error = f"Ошибка запуска контейнера бота на VPS: {err.strip()}"
            raise RuntimeError(self._last_error)

        # 4. Start narrow local proxy exposing ONLY /api/bot/v1/, then reverse SSH tunnel to it
        self._start_vps_reverse_tunnel(srv)

    def _start_vps_reverse_tunnel(self, srv: Any) -> None:
        self._stop_reverse_tunnel_sync()
        if not _ALIAS_RE.match(srv.ssh_alias):
            raise ValueError("Некорректный SSH-алиас сервера.")
        assert_target_allowed(
            ssh_alias=srv.ssh_alias,
            host=srv.host,
            domain=srv.domain,
            ssh_config_path=self.settings.ssh_config_path,
        )
        bot_proxy = BotApiLoopbackProxy(self.settings.host, self.settings.port)
        proxy_port = bot_proxy.start()
        self._bot_proxy = bot_proxy

        tunnel_cmd = [
            "ssh",
            "-N",
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
            "-R",
            f"127.0.0.1:{_REMOTE_REVERSE_PORT}:127.0.0.1:{proxy_port}",
            srv.ssh_alias,
        ]
        try:
            self._reverse_tunnel_proc = subprocess.Popen(
                tunnel_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            self._stop_reverse_tunnel_sync()
            raise
        self._reverse_tunnel_server_id = srv.id
        self._active_mode = "vps"
        self._active_server_id = srv.id
        self._started_at = datetime.now(timezone.utc).isoformat()
        self._last_error = None
        self._append_log(
            f"Бот подключён к VPS {srv.name} (reverse-туннель 127.0.0.1:{_REMOTE_REVERSE_PORT} → Bot API proxy 127.0.0.1:{proxy_port}, только /api/bot/v1/)."
        )

    async def run_supervisor_loop(self) -> None:
        """Auto-restore bot runtime & VPS reverse tunnel after panel restart or tunnel drop."""
        await asyncio.sleep(2.5)
        while True:
            try:
                cfg = self._load_raw_config()
                if cfg.get("desired_running") and cfg.get("bot_token"):
                    mode = cfg["deployment_mode"]
                    if mode == "vps" and cfg.get("server_id"):
                        if not self._is_reverse_tunnel_running():
                            srv = self.servers_repo.get_server(cfg["server_id"])
                            if srv is not None:
                                self._append_log(
                                    f"Восстанавливаю обратный SSH-туннель бота к {srv.name}..."
                                )
                                self._start_vps_reverse_tunnel(srv)
                    elif mode == "local":
                        if not self._is_local_running():
                            panel_token = self._ensure_panel_bot_api_token()
                            await self._start_local(cfg, panel_token)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"Ошибка супервизора бота: {exc}"
                self._append_log(self._last_error)
            await asyncio.sleep(15.0)

    async def stop(self) -> dict[str, Any]:
        cfg = self._load_raw_config()
        target_server_id = self._active_server_id or cfg.get("server_id")

        self._stop_local_sync()
        self._stop_reverse_tunnel_sync()

        if (self._active_mode == "vps" or cfg["deployment_mode"] == "vps") and target_server_id:
            srv = self.servers_repo.get_server(target_server_id)
            if srv and _ALIAS_RE.match(srv.ssh_alias):
                try:
                    await self._run_ssh(
                        srv.ssh_alias,
                        f"docker rm -f {_REMOTE_CONTAINER} >/dev/null 2>&1 || true",
                        timeout=25.0,
                    )
                except Exception as exc:
                    self._append_log(f"Предупреждение при остановке контейнера: {exc}")

        self._set_desired_running(False)
        self._active_mode = None
        self._active_server_id = None
        self._started_at = None
        self._append_log("Бот остановлен.")
        return self.get_status()

    async def get_logs(self, lines: int = 80) -> list[str]:
        cfg = self._load_raw_config()
        if self._active_mode == "vps" and self._active_server_id:
            srv = self.servers_repo.get_server(self._active_server_id)
            if srv and _ALIAS_RE.match(srv.ssh_alias):
                rc, out, err = await self._run_ssh(
                    srv.ssh_alias,
                    f"docker logs --tail {max(10, min(lines, 300))} {_REMOTE_CONTAINER} 2>&1 || true",
                    timeout=15.0,
                )
                if rc == 0 and out.strip():
                    token = cfg.get("bot_token") or ""
                    sanitized = out.replace(token, "***BOT_TOKEN***") if token else out
                    return sanitized.splitlines()[-lines:]
                if err.strip():
                    return [err.strip()]
        with self._lock:
            return list(self._log_lines)[-lines:]

    def _panel_bot_api_configured(self) -> bool:
        if self.settings.bot_api_token.strip():
            return True
        saved = self.settings_repo.get_json("bot_api") or {}
        return bool(str(saved.get("token") or "").strip())

    async def refresh_vps_indicators(self) -> None:
        """Read whether the bot container is running. Does not start or change it."""
        cfg = self._load_raw_config()
        if cfg["deployment_mode"] != "vps":
            self._container_running = None
            self._container_detail = ""
            return
        now = time.monotonic()
        if self._container_checked_at and now - self._container_checked_at < 15:
            return
        self._container_checked_at = now
        server_id = cfg.get("server_id")
        srv = self.servers_repo.get_server(server_id) if server_id else None
        if srv is None or not _ALIAS_RE.match(srv.ssh_alias):
            self._container_running = None
            self._container_detail = "сервер размещения не найден"
            return
        try:
            rc, out, err = await self._run_ssh(
                srv.ssh_alias,
                f"docker inspect -f '{{{{.State.Running}}}}' {_REMOTE_CONTAINER}",
                timeout=12.0,
            )
        except Exception:
            self._container_running = None
            self._container_detail = "проверка контейнера не выполнена"
            return
        text = out.strip().lower()
        if rc == 0 and text == "true":
            self._container_running = True
            self._container_detail = ""
        elif rc == 0 and text == "false":
            self._container_running = False
            self._container_detail = "контейнер остановлен"
        else:
            self._container_running = False
            combined = f"{err} {out}".lower()
            self._container_detail = (
                "контейнер не найден" if "no such object" in combined else "контейнер не запущен"
            )

    def get_status(self) -> dict[str, Any]:
        cfg = self._load_raw_config()
        local_running = self._is_local_running()
        vps_running = self._active_mode == "vps" and self._is_reverse_tunnel_running()

        if local_running:
            state = "running"
            active_mode: str = "local"
        elif vps_running:
            state = "running"
            active_mode = "vps"
        elif self._last_error:
            state = "error"
            active_mode = cfg["deployment_mode"]
        else:
            state = "stopped"
            active_mode = cfg["deployment_mode"]

        server_name: str | None = None
        if cfg["server_id"]:
            srv = self.servers_repo.get_server(cfg["server_id"])
            if srv:
                server_name = srv.name

        return {
            "state": state,
            "deployment_mode": cfg["deployment_mode"],
            "active_mode": active_mode,
            "server_id": cfg["server_id"],
            "server_name": server_name,
            "bot_token_configured": bool(cfg["bot_token"]),
            "bot_token_preview": _mask_secret(cfg["bot_token"]),
            "admin_tg_ids": cfg["admin_tg_ids"],
            "brand_name": cfg["brand_name"],
            "support_contact": cfg["support_contact"],
            "pid": self._local_proc.pid if local_running and self._local_proc else None,
            "reverse_tunnel_active": self._is_reverse_tunnel_running(),
            "container_running": self._container_running,
            "container_detail": self._container_detail,
            "bot_api_ready": self._panel_bot_api_configured()
            and (
                cfg["deployment_mode"] != "vps"
                or (self._bot_proxy is not None and self._is_reverse_tunnel_running())
            ),
            "started_at": self._started_at if state == "running" else None,
            "last_error": self._last_error,
        }

    def shutdown_sync(self) -> None:
        self._stop_local_sync()
        self._stop_reverse_tunnel_sync()
