from __future__ import annotations

import asyncio
import atexit
import json
import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.db.models import TunnelStatus, validate_ssh_alias
from app.proxy.agent_client import agent_http_client
from app.ssh.safety import assert_target_allowed


# Same-host agent. The packaged Linux panel uses a private Unix socket.
LOCAL_AGENT_ALIAS = "gutpanel-this-host"


@dataclass
class _ManagedTunnel:
    server_id: str
    ssh_alias: str
    local_port: int
    remote_port: int
    process: asyncio.subprocess.Process | None = None
    state: str = "disconnected"
    last_error: str | None = None
    direct: bool = False


class SSHTunnelManager:
    """Manages local SSH port-forward tunnels to remote vps-agent instances."""

    def __init__(
        self,
        port_start: int = 17700,
        port_end: int = 17999,
        health_timeout: float = 2.0,
        state_file: Path | None = None,
        local_agent_socket: Path | None = None,
        local_agent_port: int = 7777,
    ) -> None:
        self.port_start = port_start
        self.port_end = port_end
        self.health_timeout = health_timeout
        self.state_file = state_file
        self._local_agent_socket = local_agent_socket
        self._local_agent_port = local_agent_port
        self._tunnels: dict[str, _ManagedTunnel] = {}
        self._manually_disconnected: set[str] = set()
        self._lock = asyncio.Lock()
        atexit.register(self._terminate_all_sync)

    def _persist_pid_state(self) -> None:
        if self.state_file is None:
            return
        records = [
            {
                "pid": t.process.pid,
                "server_id": t.server_id,
                "ssh_alias": t.ssh_alias,
                "local_port": t.local_port,
                "remote_port": t.remote_port,
            }
            for t in self._tunnels.values()
            if self._is_process_alive(t.process) and t.process is not None
        ]
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.state_file.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.state_file)
        except OSError:
            pass

    @staticmethod
    def _matches_tunnel_cmdline(pid: int, local_port: int, remote_port: int) -> bool:
        try:
            res = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if res.returncode != 0:
            return False
        cmd = res.stdout.strip()
        expected_fwd = f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}"
        return "ssh" in cmd and expected_fwd in cmd

    def cleanup_orphaned_tunnels(self) -> int:
        """Terminate stale SSH tunnel processes left over from a previous backend run."""
        if self.state_file is None or not self.state_file.is_file():
            return 0
        try:
            records = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return 0
        if not isinstance(records, list):
            return 0

        cleaned = 0
        for rec in records:
            if not isinstance(rec, dict):
                continue
            pid = rec.get("pid")
            local_port = rec.get("local_port")
            remote_port = rec.get("remote_port")
            if not isinstance(pid, int) or pid <= 1:
                continue
            if not isinstance(local_port, int) or not isinstance(remote_port, int):
                continue
            if not self._matches_tunnel_cmdline(pid, local_port, remote_port):
                continue
            try:
                os.kill(pid, signal.SIGTERM)
                cleaned += 1
                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline:
                    try:
                        os.kill(pid, 0)
                        time.sleep(0.1)
                    except ProcessLookupError:
                        break
                else:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            except (ProcessLookupError, PermissionError, OSError):
                continue

        self._persist_pid_state()
        return cleaned

    def _terminate_all_sync(self) -> None:
        for managed in list(self._tunnels.values()):
            proc = managed.process
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
        self._tunnels.clear()
        self._persist_pid_state()

    def is_manually_disconnected(self, server_id: str) -> bool:
        return server_id in self._manually_disconnected

    def _allocate_local_port(self) -> int:
        used = {t.local_port for t in self._tunnels.values()}
        if self._local_agent_socket is not None:
            used.add(self._local_agent_port)
        for port in range(self.port_start, self.port_end + 1):
            if port in used:
                continue
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind(("127.0.0.1", port))
                    return port
                except OSError:
                    continue
        raise RuntimeError("Нет свободных локальных портов для SSH-туннеля")

    @staticmethod
    def _is_process_alive(proc: asyncio.subprocess.Process | None) -> bool:
        return proc is not None and proc.returncode is None

    async def _wait_for_port(self, port: int, proc: asyncio.subprocess.Process, timeout: float = 8.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if proc.returncode is not None:
                stderr_data = b""
                if proc.stderr is not None:
                    stderr_data = await proc.stderr.read()
                msg = stderr_data.decode("utf-8", errors="replace").strip()
                raise RuntimeError(msg or f"SSH-процесс завершился с кодом {proc.returncode}")

            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(0.2)

        raise TimeoutError(f"Таймаут ожидания локального порта туннеля 127.0.0.1:{port}")

    async def check_agent_health(self, local_port: int) -> bool:
        url = f"http://127.0.0.1:{local_port}/api/health"
        socket_path = self._local_agent_socket if local_port == self._local_agent_port else None
        try:
            async with agent_http_client(self.health_timeout, socket_path) as client:
                resp = await client.get(url)
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def connect(
        self,
        server_id: str,
        ssh_alias: str,
        remote_port: int = 7777,
    ) -> TunnelStatus:
        alias = validate_ssh_alias(ssh_alias)
        if alias == LOCAL_AGENT_ALIAS:
            assert_target_allowed(host=alias)
            assert_target_allowed(host="127.0.0.1")
            return await self._connect_direct(server_id, alias, remote_port)
        assert_target_allowed(ssh_alias=alias)
        async with self._lock:
            self._manually_disconnected.discard(server_id)
            existing = self._tunnels.get(server_id)
            if existing and self._is_process_alive(existing.process):
                healthy = await self.check_agent_health(existing.local_port)
                return self._to_status(existing, healthy)

            local_port = self._allocate_local_port()
            managed = _ManagedTunnel(
                server_id=server_id,
                ssh_alias=alias,
                local_port=local_port,
                remote_port=remote_port,
                state="connecting",
            )
            self._tunnels[server_id] = managed

            cmd = [
                "ssh",
                "-N",
                "-T",
                "-o",
                "BatchMode=yes",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ServerAliveCountMax=3",
                "-L",
                f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}",
                "--",
                alias,
            ]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                managed.process = proc
                self._persist_pid_state()
                await self._wait_for_port(local_port, proc)
                managed.state = "connected"
                managed.last_error = None
                if proc.stderr is not None:
                    async def _drain_stderr(stream: asyncio.StreamReader) -> None:
                        try:
                            while await stream.read(4096):
                                pass
                        except Exception:
                            pass

                    asyncio.create_task(_drain_stderr(proc.stderr))
            except Exception as exc:
                managed.state = "error"
                managed.last_error = str(exc)
                if managed.process and managed.process.returncode is None:
                    managed.process.terminate()
                    try:
                        await asyncio.wait_for(managed.process.wait(), timeout=3.0)
                    except TimeoutError:
                        managed.process.kill()
                self._persist_pid_state()
                return self._to_status(managed, False)

            healthy = await self.check_agent_health(local_port)
            return self._to_status(managed, healthy)

    async def _connect_direct(self, server_id: str, alias: str, remote_port: int) -> TunnelStatus:
        """Reach the local agent without an SSH session."""
        async with self._lock:
            self._manually_disconnected.discard(server_id)
            if self._local_agent_socket is not None and remote_port != self._local_agent_port:
                self._tunnels.pop(server_id, None)
                return TunnelStatus(
                    server_id=server_id,
                    state="error",
                    last_error=f"Для локального vps-agent настроен порт {self._local_agent_port}.",
                )
            if any(t.local_port == remote_port for key, t in self._tunnels.items() if key != server_id):
                return TunnelStatus(
                    server_id=server_id, state="error", last_error="Порт уже используется другим подключением."
                )
            managed = _ManagedTunnel(
                server_id=server_id,
                ssh_alias=alias,
                local_port=remote_port,
                remote_port=remote_port,
                state="connecting",
                direct=True,
            )
            self._tunnels[server_id] = managed
            healthy = await self.check_agent_health(remote_port)
            if healthy:
                managed.state = "connected"
                managed.last_error = None
            else:
                managed.state = "error"
                target = self._local_agent_socket or f"127.0.0.1:{remote_port}"
                managed.last_error = f"Локальный агент ({target}) не ответил на /api/health."
            return self._to_status(managed, healthy)

    async def disconnect(self, server_id: str, *, manual: bool = True) -> TunnelStatus:
        async with self._lock:
            if manual:
                self._manually_disconnected.add(server_id)
            managed = self._tunnels.pop(server_id, None)
            if managed and managed.process and managed.process.returncode is None:
                managed.process.terminate()
                try:
                    await asyncio.wait_for(managed.process.wait(), timeout=3.0)
                except TimeoutError:
                    managed.process.kill()
            self._persist_pid_state()
            return TunnelStatus(server_id=server_id, state="disconnected")

    async def get_status(self, server_id: str, check_health: bool = False) -> TunnelStatus:
        managed = self._tunnels.get(server_id)
        if not managed:
            return TunnelStatus(server_id=server_id, state="disconnected")

        if (
            managed.state == "connected"
            and not managed.direct
            and not self._is_process_alive(managed.process)
        ):
            managed.state = "error"
            managed.last_error = f"SSH-туннель неожиданно завершился (код {managed.process.returncode if managed.process else 'unknown'})"

        healthy = False
        if check_health and managed.state == "connected":
            healthy = await self.check_agent_health(managed.local_port)
        return self._to_status(managed, healthy)

    def get_local_port(self, server_id: str) -> int | None:
        managed = self._tunnels.get(server_id)
        if not managed or managed.state != "connected":
            return None
        if managed.direct or self._is_process_alive(managed.process):
            return managed.local_port
        return None

    async def close_all(self) -> None:
        server_ids = list(self._tunnels.keys())
        for sid in server_ids:
            await self.disconnect(sid, manual=False)

    @staticmethod
    def _to_status(managed: _ManagedTunnel, healthy: bool) -> TunnelStatus:
        return TunnelStatus(
            server_id=managed.server_id,
            state=managed.state,  # type: ignore[arg-type]
            local_port=managed.local_port if managed.state == "connected" else None,
            remote_port=managed.remote_port,
            pid=managed.process.pid if managed.process and managed.process.returncode is None else None,
            agent_healthy=healthy,
            last_error=managed.last_error,
        )
