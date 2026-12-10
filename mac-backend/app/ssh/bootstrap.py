from __future__ import annotations

import asyncio
import io
import re
import tarfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.db.models import validate_ssh_alias
from app.ssh.safety import assert_target_allowed


def _validate_allowed_alias(ssh_alias: str) -> str:
    alias = validate_ssh_alias(ssh_alias)
    assert_target_allowed(ssh_alias=alias)
    return alias


class PreflightReport(BaseModel):
    ssh_alias: str
    reachable: bool
    os_pretty: str = ""
    virtualization: str = ""
    disk_root: str = ""
    docker_version: str = ""
    agent_running: bool = False
    busy_ports: list[str] = []
    error: str | None = None


PREFLIGHT_REMOTE_SCRIPT = (
    "set -u; "
    "OS=$(. /etc/os-release 2>/dev/null && printf '%s' \"${PRETTY_NAME:-unknown}\" || echo unknown); "
    "VIRT=$(systemd-detect-virt 2>/dev/null || echo unknown); "
    "DISK=$(df -h / | awk 'NR==2 {print $3\"/\"$2\" (\"$5\")\"}'); "
    "DOCKER=$(docker --version 2>/dev/null || echo missing); "
    "AGENT=$(curl -fsS --max-time 2 http://127.0.0.1:7777/api/health >/dev/null 2>&1 && echo up || echo down); "
    "PORTS=$(ss -ltnup 2>/dev/null | awk '{print $5}' | grep -E ':(80|443|7777)$' | sort -u | tr '\\n' ',' | sed 's/,$//'); "
    "printf 'OS=%s\\nVIRT=%s\\nDISK=%s\\nDOCKER=%s\\nAGENT=%s\\nPORTS=%s\\n' \"$OS\" \"$VIRT\" \"$DISK\" \"$DOCKER\" \"$AGENT\" \"$PORTS\""
)


async def run_ssh_preflight(ssh_alias: str, timeout: float = 15.0) -> PreflightReport:
    """Read-only SSH check of a target VPS before installing or connecting vps-agent."""
    alias = _validate_allowed_alias(ssh_alias)
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "--",
        alias,
        PREFLIGHT_REMOTE_SCRIPT,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        return PreflightReport(
            ssh_alias=alias,
            reachable=False,
            error="Таймаут SSH-подключения",
        )
    except OSError as exc:
        return PreflightReport(
            ssh_alias=alias,
            reachable=False,
            error=str(exc),
        )

    if proc.returncode != 0:
        err = stderr_bytes.decode("utf-8", errors="replace").strip()
        return PreflightReport(
            ssh_alias=alias,
            reachable=False,
            error=err or f"SSH вернул код {proc.returncode}",
        )

    parsed: dict[str, str] = {}
    for line in stdout_bytes.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()

    busy_raw = parsed.get("PORTS", "").strip()
    busy_ports = [p for p in busy_raw.split(",") if p] if busy_raw else []
    return PreflightReport(
        ssh_alias=alias,
        reachable=True,
        os_pretty=parsed.get("OS", ""),
        virtualization=parsed.get("VIRT", ""),
        disk_root=parsed.get("DISK", ""),
        docker_version=parsed.get("DOCKER", ""),
        agent_running=parsed.get("AGENT") == "up",
        busy_ports=busy_ports,
    )


async def enable_bbr_via_ssh(ssh_alias: str, timeout: float = 15.0) -> dict[str, object]:
    """Enable TCP BBR + fq on the target VPS via sysctl.d drop-in over SSH."""
    alias = _validate_allowed_alias(ssh_alias)
    script = (
        "set -e; "
        "cat >/etc/sysctl.d/99-vpspanel-bbr.conf <<'EOF'\n"
        "net.core.default_qdisc=fq\n"
        "net.ipv4.tcp_congestion_control=bbr\n"
        "EOF\n"
        "sysctl -p /etc/sysctl.d/99-vpspanel-bbr.conf >/dev/null; "
        "printf 'CC=%s\\nQDISC=%s\\n' \"$(sysctl -n net.ipv4.tcp_congestion_control)\" \"$(sysctl -n net.core.default_qdisc)\""
    )
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", alias, script]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(stderr_b.decode("utf-8", errors="replace").strip() or "Не удалось включить BBR")
    parsed: dict[str, str] = {}
    for line in stdout_b.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()
    cc = parsed.get("CC", "unknown")
    return {
        "ok": cc == "bbr",
        "enabled": cc == "bbr",
        "current": cc,
        "default_qdisc": parsed.get("QDISC", "unknown"),
    }


async def disable_bbr_via_ssh(ssh_alias: str, timeout: float = 15.0) -> dict[str, object]:
    """Disable TCP BBR (switch back to cubic + fq_codel and remove 99-vpspanel-bbr.conf)."""
    alias = _validate_allowed_alias(ssh_alias)
    script = (
        "set -e; "
        "rm -f /etc/sysctl.d/99-vpspanel-bbr.conf; "
        "sysctl -w net.core.default_qdisc=fq_codel >/dev/null 2>&1 || true; "
        "sysctl -w net.ipv4.tcp_congestion_control=cubic >/dev/null; "
        "printf 'CC=%s\\nQDISC=%s\\n' \"$(sysctl -n net.ipv4.tcp_congestion_control)\" \"$(sysctl -n net.core.default_qdisc)\""
    )
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", alias, script]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(stderr_b.decode("utf-8", errors="replace").strip() or "Не удалось выключить BBR")
    parsed: dict[str, str] = {}
    for line in stdout_b.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()
    cc = parsed.get("CC", "unknown")
    return {
        "ok": cc != "bbr",
        "enabled": cc == "bbr",
        "current": cc,
        "default_qdisc": parsed.get("QDISC", "unknown"),
    }


RESERVED_SSH_PORTS = {80, 443, 7777, 10443, 10444, 18080, 51820}


class ServerSecurityStatus(BaseModel):
    ssh_alias: str
    reachable: bool
    ssh_ports: list[int] = []
    password_auth: str = "unknown"
    ufw_status: str = "unknown"
    fail2ban_status: str = "unknown"
    error: str | None = None


async def check_vps_security_via_ssh(
    ssh_alias: str, timeout: float = 15.0
) -> ServerSecurityStatus:
    """Read-only audit of SSH port, PasswordAuthentication, UFW and fail2ban."""
    alias = _validate_allowed_alias(ssh_alias)
    script = (
        "set -u; "
        "PORTS=$(sshd -T 2>/dev/null | awk '/^port / {printf \"%s,\", $2}' | sed 's/,$//'); "
        "PASS=$(sshd -T 2>/dev/null | awk '/^passwordauthentication / {print $2; exit}'); "
        "UFW=$(command -v ufw >/dev/null 2>&1 && (ufw status 2>/dev/null | head -n1 | awk '{print $2}') || echo missing); "
        "F2B=$(systemctl is-active fail2ban 2>/dev/null || (command -v fail2ban-client >/dev/null 2>&1 && echo inactive || echo missing)); "
        "printf 'PORTS=%s\\nPASS=%s\\nUFW=%s\\nF2B=%s\\n' \"${PORTS:-22}\" \"${PASS:-unknown}\" \"${UFW:-unknown}\" \"${F2B:-missing}\""
    )
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", alias, script]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (TimeoutError, OSError) as exc:
        return ServerSecurityStatus(ssh_alias=alias, reachable=False, error=str(exc))

    if proc.returncode != 0:
        return ServerSecurityStatus(
            ssh_alias=alias,
            reachable=False,
            error=err_b.decode("utf-8", errors="replace").strip()
            or f"SSH вернул код {proc.returncode}",
        )

    parsed: dict[str, str] = {}
    for line in out_b.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()

    ports: list[int] = []
    for raw_p in parsed.get("PORTS", "").split(","):
        if raw_p.strip().isdigit():
            ports.append(int(raw_p.strip()))

    return ServerSecurityStatus(
        ssh_alias=alias,
        reachable=True,
        ssh_ports=ports or [22],
        password_auth=parsed.get("PASS", "unknown"),
        ufw_status=parsed.get("UFW", "unknown"),
        fail2ban_status=parsed.get("F2B", "missing"),
    )


async def change_ssh_port_via_ssh(
    ssh_alias: str,
    new_port: int,
    keep_old_port: bool = True,
    timeout: float = 20.0,
) -> dict[str, object]:
    """
    Safely configure a new SSH port via /etc/ssh/sshd_config.d/99-vpspanel-port.conf:
    1) Opens new_port in UFW (if active) and enables BOTH current + new_port in sshd.
    2) Verifies real SSH login on new_port from Mac.
    3) Automatically rolls back if verification fails.
    4) Optionally closes old port only after new_port is proven reachable.
    """
    alias = _validate_allowed_alias(ssh_alias)
    if new_port < 1024 or new_port > 65535 or new_port in RESERVED_SSH_PORTS:
        raise ValueError(
            "Выберите порт от 1024 до 65535 (кроме занятых сервисами: 7777, 10443, 10444, 18080, 51820)"
        )

    current_sec = await check_vps_security_via_ssh(alias, timeout=timeout)
    if not current_sec.reachable:
        raise RuntimeError(current_sec.error or "Сервер недоступен по SSH")
    old_port = current_sec.ssh_ports[0] if current_sec.ssh_ports else 22

    # Step 1: add new_port alongside old_port + ufw allow + sshd -t + reload
    stage1_script = (
        "set -e; "
        "mkdir -p /etc/ssh/sshd_config.d; "
        f"if command -v ufw >/dev/null 2>&1 && ufw status | grep -q 'Status: active'; then ufw allow {new_port}/tcp >/dev/null; fi; "
        f"printf 'Port %s\\nPort %s\\n' {old_port} {new_port} >/etc/ssh/sshd_config.d/99-vpspanel-port.conf; "
        "sshd -t; "
        "(systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || service ssh reload)"
    )
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "--",
        alias,
        stage1_script,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            err_b.decode("utf-8", errors="replace").strip()
            or "Не удалось применить конфигурацию нового SSH-порта"
        )

    # Step 2: test connecting from Mac to new_port
    probe_proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=8",
        "-p",
        str(new_port),
        "--",
        alias,
        "echo VPSPANEL_SSH_PORT_OK",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    probe_out, probe_err = await asyncio.wait_for(probe_proc.communicate(), timeout=15.0)
    probe_ok = (
        probe_proc.returncode == 0
        and "VPSPANEL_SSH_PORT_OK" in probe_out.decode("utf-8", errors="replace")
    )

    if not probe_ok:
        # Automatic rollback
        rollback_script = (
            "rm -f /etc/ssh/sshd_config.d/99-vpspanel-port.conf && "
            "(systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || service ssh reload)"
        )
        rb_proc = await asyncio.create_subprocess_exec(
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "--",
            alias,
            rollback_script,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(rb_proc.communicate(), timeout=15.0)
        return {
            "ok": False,
            "rolled_back": True,
            "old_port": old_port,
            "new_port": new_port,
            "message": (
                f"Порт {new_port} не ответил при проверке с Mac — выполнен автоматический откат на порт {old_port}. "
                f"Детали: {probe_err.decode('utf-8', errors='replace').strip()}"
            ),
        }

    # Step 3: optionally keep only new_port, and keep fail2ban sshd jail aligned with active SSH port(s)
    active_f2b_ports = f"{old_port},{new_port}" if (keep_old_port and new_port != old_port) else str(new_port)
    f2b_sync_snippet = (
        "if [ -d /etc/fail2ban ]; then "
        "mkdir -p /etc/fail2ban/jail.d; "
        f"printf '[sshd]\\nenabled = true\\nport = {active_f2b_ports}\\n' >/etc/fail2ban/jail.d/vpspanel-sshd.local; "
        "systemctl restart fail2ban >/dev/null 2>&1 || true; "
        "fi"
    )
    if not keep_old_port and new_port != old_port:
        finalize_script = (
            "set -e; "
            f"printf 'Port %s\\n' {new_port} >/etc/ssh/sshd_config.d/99-vpspanel-port.conf; "
            "sshd -t; "
            "(systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || service ssh reload); "
            f"{f2b_sync_snippet}"
        )
        fin_proc = await asyncio.create_subprocess_exec(
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-p",
            str(new_port),
            "--",
            alias,
            finalize_script,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        fin_out, fin_err = await asyncio.wait_for(fin_proc.communicate(), timeout=timeout)
        if fin_proc.returncode != 0:
            err_detail = (
                fin_err.decode("utf-8", errors="replace").strip()
                or fin_out.decode("utf-8", errors="replace").strip()
            )
            return {
                "ok": False,
                "rolled_back": False,
                "old_port": old_port,
                "new_port": new_port,
                "keep_old_port": True,
                "message": (
                    f"Новый SSH-порт {new_port} проверен, но закрыть старый порт {old_port} не удалось "
                    f"(код {fin_proc.returncode}): {err_detail or 'проверьте sshd_config вручную'}"
                ),
            }

    return {
        "ok": True,
        "rolled_back": False,
        "old_port": old_port,
        "new_port": new_port,
        "keep_old_port": keep_old_port,
        "message": (
            f"Новый SSH-порт {new_port} проверен с Mac и активен. "
            + (
                f"Старый порт {old_port} временно оставлен открытым — добавьте 'Port {new_port}' в ~/.ssh/config для '{alias}', затем можно закрыть {old_port}."
                if keep_old_port
                else f"Старый порт {old_port} закрыт. Обновите 'Port {new_port}' в ~/.ssh/config для '{alias}'."
            )
        ),
    }


class BootstrapStep(BaseModel):
    id: str
    title: str
    status: Literal["ok", "skipped", "fail"]
    detail: str = ""


class BootstrapReport(BaseModel):
    ok: bool
    steps: list[BootstrapStep]
    error: str | None = None


_AGENT_EXCLUDES = {".venv", ".pytest_cache", "__pycache__", "data", ".mypy_cache", ".ruff_cache"}


def pack_vps_agent_tar_gz(agent_src_dir: Path) -> bytes:
    """Pack local vps-agent directory into an in-memory tar.gz archive for SSH bootstrap."""
    root = Path(agent_src_dir).resolve()
    if not (root / "install.sh").is_file() or not (root / "Dockerfile").is_file():
        raise FileNotFoundError(f"Каталог исходников vps-agent не найден: {root}")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for item in sorted(root.rglob("*")):
            rel = item.relative_to(root)
            if any(part in _AGENT_EXCLUDES for part in rel.parts):
                continue
            if item.suffix in {".pyc", ".pyo"} or item.name == ".DS_Store":
                continue
            tar.add(item, arcname=str(rel), recursive=False)
    return buf.getvalue()


async def install_vps_agent_via_ssh(
    ssh_alias: str,
    agent_src_dir: Path,
    timeout: float = 240.0,
) -> str:
    """Upload vps-agent via SSH stdin and run install.sh (Docker + 127.0.0.1:7777 + healthcheck)."""
    alias = _validate_allowed_alias(ssh_alias)
    archive = pack_vps_agent_tar_gz(agent_src_dir)
    remote_cmd = (
        "set -e; "
        "mkdir -p /opt/vpspanel/agent-src && "
        "tar -xzf - -C /opt/vpspanel/agent-src && "
        "bash /opt/vpspanel/agent-src/install.sh"
    )
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=12",
        "--",
        alias,
        remote_cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(input=archive), timeout=timeout)
    out_txt = out_b.decode("utf-8", errors="replace").strip()
    err_txt = err_b.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        raise RuntimeError(err_txt or out_txt or f"install.sh завершился с кодом {proc.returncode}")
    lines = [ln.strip() for ln in out_txt.splitlines() if ln.strip()]
    return lines[-1] if lines else "vps-agent установлен и отвечает на 127.0.0.1:7777"


def _build_ufw_udp_allow_commands(
    udp_ports: list[int] | None = None,
    udp_ranges: list[str] | None = None,
) -> str:
    """Validate and render UFW allow commands for dynamic UDP ports and port-hopping ranges (P1)."""
    ports_set: set[int] = set()
    for p in (udp_ports if udp_ports is not None else [443, 51820]):
        pi = int(p)
        if not (1 <= pi <= 65535):
            raise ValueError(f"Некорректный UDP порт для UFW: {p}")
        ports_set.add(pi)

    cmds: list[str] = [f"ufw allow {p}/udp >/dev/null; " for p in sorted(ports_set)]
    for rng in (udp_ranges or []):
        cleaned = str(rng).strip()
        if not cleaned:
            continue
        m = re.match(r"^(\d{4,5})-(\d{4,5})\Z", cleaned)
        if not m:
            raise ValueError(f"Некорректный UDP диапазон для UFW: {rng}")
        start, end = int(m.group(1)), int(m.group(2))
        if not (1024 <= start < end <= 65535):
            raise ValueError(f"UDP диапазон вне пределов 1024-65535: {rng}")
        cmds.append(f"ufw allow {start}:{end}/udp >/dev/null; ")
    return "".join(cmds)


async def configure_ufw_via_ssh(
    ssh_alias: str,
    timeout: float = 45.0,
    *,
    udp_ports: list[int] | None = None,
    udp_ranges: list[str] | None = None,
) -> str:
    """Safely configure UFW allowing current SSH port(s) plus active VPN TCP/UDP ports and hopping ranges."""
    alias = _validate_allowed_alias(ssh_alias)
    udp_cmds = _build_ufw_udp_allow_commands(udp_ports, udp_ranges)
    script = (
        "set -e; "
        "if ! command -v ufw >/dev/null 2>&1; then "
        "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq ufw >/dev/null; "
        "fi; "
        "SSH_PORTS=$(sshd -T 2>/dev/null | awk '/^port / {print $2}'); "
        "for p in ${SSH_PORTS:-22}; do ufw allow \"${p}/tcp\" >/dev/null; done; "
        "ufw allow 80/tcp >/dev/null; "
        "ufw allow 443/tcp >/dev/null; "
        f"{udp_cmds}"
        "ufw default deny incoming >/dev/null; "
        "ufw default allow outgoing >/dev/null; "
        "ufw --force enable >/dev/null; "
        "printf 'UFW=%s PORTS=%s' \"$(ufw status | head -n1)\" \"$(echo ${SSH_PORTS:-22} | tr '\\n' ',')\""
    )
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "--",
        alias,
        script,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(err_b.decode("utf-8", errors="replace").strip() or "Ошибка настройки UFW")
    return out_b.decode("utf-8", errors="replace").strip() or "UFW активен"


async def harden_vps_via_ssh(
    ssh_alias: str,
    timeout: float = 90.0,
    *,
    udp_ports: list[int] | None = None,
    udp_ranges: list[str] | None = None,
) -> dict[str, object]:
    """
    Harden VPS over SSH safely:
    1) Verifies SSH authorized_keys exists before disabling password login.
    2) Disables SSH PasswordAuthentication via drop-in + sshd -t + reload.
    3) Configures and enables UFW (all active SSH ports + 80/443 TCP + actual VPN UDP ports/ranges).
    4) Installs/enables fail2ban.
    5) Verifies key-based SSH login from Mac still succeeds.
    """
    alias = _validate_allowed_alias(ssh_alias)
    udp_cmds = _build_ufw_udp_allow_commands(udp_ports, udp_ranges)
    script = (
        "set -e; "
        "if [ ! -s /root/.ssh/authorized_keys ]; then "
        "echo 'ОТМЕНА: /root/.ssh/authorized_keys пуст — нельзя отключать вход по паролю' >&2; exit 2; "
        "fi; "
        "mkdir -p /etc/ssh/sshd_config.d; "
        "rm -f /etc/ssh/sshd_config.d/98-vpspanel-hardening.conf; "
        "cat >/etc/ssh/sshd_config.d/00-vpspanel-hardening.conf <<'EOF'\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "ChallengeResponseAuthentication no\n"
        "PubkeyAuthentication yes\n"
        "PermitRootLogin prohibit-password\n"
        "EOF\n"
        "sshd -t; "
        "(systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || service ssh reload); "
        "export DEBIAN_FRONTEND=noninteractive; "
        "NEED_PKG=''; "
        "command -v ufw >/dev/null 2>&1 || NEED_PKG=\"$NEED_PKG ufw\"; "
        "command -v fail2ban-client >/dev/null 2>&1 || NEED_PKG=\"$NEED_PKG fail2ban\"; "
        "if [ -n \"$NEED_PKG\" ]; then apt-get update -qq && apt-get install -y -qq $NEED_PKG >/dev/null; fi; "
        "SSH_PORTS=$(sshd -T 2>/dev/null | awk '/^port / {print $2}'); "
        "for p in ${SSH_PORTS:-22}; do ufw allow \"${p}/tcp\" >/dev/null; done; "
        "ufw allow 80/tcp >/dev/null; "
        "ufw allow 443/tcp >/dev/null; "
        f"{udp_cmds}"
        "ufw default deny incoming >/dev/null; "
        "ufw default allow outgoing >/dev/null; "
        "ufw --force enable >/dev/null; "
        "SSH_PORTS_CSV=$(echo ${SSH_PORTS:-22} | tr ' \\n' ',' | sed 's/,,*/,/g; s/^,//; s/,$//'); "
        "mkdir -p /etc/fail2ban/jail.d; "
        "printf '[sshd]\\nenabled = true\\nport = %s\\n' \"${SSH_PORTS_CSV:-ssh}\" >/etc/fail2ban/jail.d/vpspanel-sshd.local; "
        "systemctl enable fail2ban >/dev/null 2>&1 || true; "
        "systemctl restart fail2ban >/dev/null 2>&1 || true; "
        "echo HARDEN_OK"
    )
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=12",
        "--",
        alias,
        script,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            err_b.decode("utf-8", errors="replace").strip()
            or out_b.decode("utf-8", errors="replace").strip()
            or "Не удалось применить hardening VPS"
        )

    sec = await check_vps_security_via_ssh(alias, timeout=15.0)
    return {
        "ok": sec.reachable and sec.password_auth == "no" and sec.ufw_status == "active",
        "security": sec.model_dump(),
        "message": (
            f"Защита применена: вход по паролю={sec.password_auth}, "
            f"UFW={sec.ufw_status}, fail2ban={sec.fail2ban_status}, SSH-порты={sec.ssh_ports}"
        ),
    }


async def sync_ufw_port_via_ssh(
    ssh_alias: str,
    port: int,
    allow: bool,
    proto: str = "tcp",
    timeout: float = 15.0,
) -> dict[str, object]:
    """Open or close a specific port in UFW over SSH if UFW is active."""
    alias = _validate_allowed_alias(ssh_alias)
    if not isinstance(port, int) or port < 1024 or port > 65535:
        raise ValueError("Порт должен быть в диапазоне 1024–65535")
    if proto not in {"tcp", "udp"}:
        raise ValueError("Протокол должен быть tcp или udp")

    rule_cmd = (
        f"ufw allow {port}/{proto} >/dev/null"
        if allow
        else f"ufw delete allow {port}/{proto} >/dev/null 2>&1 || true"
    )
    script = (
        "if command -v ufw >/dev/null 2>&1 && ufw status | grep -q 'Status: active'; then "
        f"{rule_cmd}; echo UFW_UPDATED; "
        "else echo UFW_INACTIVE; fi"
    )
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "--",
        alias,
        script,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        return {
            "updated": False,
            "error": err_b.decode("utf-8", errors="replace").strip() or "UFW error",
        }
    out = out_b.decode("utf-8", errors="replace").strip()
    return {
        "updated": "UFW_UPDATED" in out,
        "ufw_active": "UFW_UPDATED" in out,
        "port": port,
        "proto": proto,
        "allow": allow,
    }


async def fetch_agent_token_via_ssh(
    ssh_alias: str,
    timeout: float = 10.0,
) -> str | None:
    """Read vps-agent API token from /opt/vpspanel/data/.agent_token over SSH if present.

    Tries direct read first, then falls back to non-interactive `sudo -n cat` when the SSH
    alias connects as a non-root user.
    """
    alias = _validate_allowed_alias(ssh_alias)
    remote_cmd = (
        "if [ -r /opt/vpspanel/data/.agent_token ]; then "
        "cat /opt/vpspanel/data/.agent_token; "
        "elif command -v sudo >/dev/null 2>&1; then "
        "sudo -n cat /opt/vpspanel/data/.agent_token 2>/dev/null; "
        "else exit 13; fi"
    )
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=8",
        "--",
        alias,
        remote_cmd,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (TimeoutError, OSError):
        return None
    if proc.returncode != 0:
        return None
    token = out_b.decode("utf-8", errors="replace").strip()
    return token or None


async def cleanup_vps_via_ssh(
    ssh_alias: str,
    mode: str,
    timeout: float = 90.0,
) -> str:
    """Safely clean VPSPanel stack or full VPSPanel installation on a VPS without touching SSH/UFW/Docker."""
    if mode not in {"clean_stack", "clean_vps"}:
        raise ValueError(f"Неподдерживаемый режим очистки VPS: {mode}")
    alias = _validate_allowed_alias(ssh_alias)

    stack_containers = (
        "vpspanel-gateway-haproxy vpspanel-gateway-nginx vpspanel-xray "
        "vpspanel-hysteria2 vpspanel-amneziawg vpspanel-warp vpspanel-adguard"
    )
    script_parts = [
        "set -e; ",
        "if command -v docker >/dev/null 2>&1; then ",
        "  if [ -f /opt/vpspanel/data/docker-compose.yml ]; then ",
        "    docker compose -p vpspanel-stack -f /opt/vpspanel/data/docker-compose.yml down --remove-orphans >/dev/null 2>&1 || true; ",
        "  fi; ",
        f"  docker rm -f {stack_containers} >/dev/null 2>&1 || true; ",
        "fi; ",
        "if command -v iptables >/dev/null 2>&1; then ",
        "  iptables -t nat -S PREROUTING 2>/dev/null | grep 'vpspanel-hy2-hop' | while read -r line; do ",
        "    rule=\"${line#-A }\"; iptables -t nat -D $rule 2>/dev/null || true; ",
        "  done; ",
        "fi; ",
    ]
    if mode == "clean_vps":
        script_parts.extend(
            [
                "if command -v docker >/dev/null 2>&1; then ",
                "  docker rm -f vpspanel-agent >/dev/null 2>&1 || true; ",
                "  docker rmi -f vpspanel-agent:latest vpspanel-agent:rollback >/dev/null 2>&1 || true; ",
                "fi; ",
                "rm -rf /opt/vpspanel; ",
                "echo CLEAN_VPS_OK",
            ]
        )
    else:
        script_parts.append("echo CLEAN_STACK_OK")

    script = "".join(script_parts)
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=12",
        "--",
        alias,
        script,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            err_b.decode("utf-8", errors="replace").strip()
            or out_b.decode("utf-8", errors="replace").strip()
            or "Не удалось выполнить очистку на VPS"
        )
    return (
        "Стек, vps-agent и /opt/vpspanel удалены с VPS"
        if mode == "clean_vps"
        else "VPN-стек и правила port hopping остановлены и удалены с VPS"
    )
