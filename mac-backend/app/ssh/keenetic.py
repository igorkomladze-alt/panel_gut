from __future__ import annotations

import asyncio
import json
import shlex
from datetime import datetime, timezone

from app.db.models import KeeneticProfile, KeeneticPushResult, KeeneticTestResult
from app.ssh.safety import assert_target_allowed
from app.ssh.tunnel import validate_ssh_alias


def validate_keenetic_target(ssh_target: str) -> str:
    """Validate Keenetic SSH target (alias or user@host) and enforce production isolation."""
    clean = ssh_target.strip()
    if not clean or clean.startswith("-"):
        raise ValueError("Некорректный SSH-адрес роутера")
    if "@" in clean:
        parts = clean.split("@")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError("Некорректный SSH-адрес роутера (ожидается alias или user@host)")
        user_part, host_part = parts
        validate_ssh_alias(user_part)
        validate_ssh_alias(host_part)
    else:
        host_part = clean
        validate_ssh_alias(host_part)
    assert_target_allowed(ssh_alias=host_part, host=host_part, domain=host_part)
    return clean


def _build_ssh_base(profile: KeeneticProfile) -> list[str]:
    safe_target = validate_keenetic_target(profile.ssh_target)
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=8",
        "-p",
        str(profile.port),
        "--",
        safe_target,
    ]


async def test_keenetic_connection(
    profile: KeeneticProfile, timeout: float = 12.0
) -> KeeneticTestResult:
    """Read-only SSH check of a local Keenetic Entware/XKeen router."""
    validate_keenetic_target(profile.ssh_target)
    qdir = shlex.quote(profile.configs_dir)
    script = (
        f"DIR_OK=$([ -d {qdir} ] && echo yes || echo no); "
        "XKEEN=$(command -v xkeen >/dev/null 2>&1 && echo yes || echo no); "
        "DISK=$(df -h /opt 2>/dev/null | awk 'NR==2 {print $3\"/\"$2\" (\"$5\")\"}'); "
        "printf 'DIR_OK=%s\\nXKEEN=%s\\nDISK=%s\\n' \"$DIR_OK\" \"$XKEEN\" \"$DISK\""
    )
    cmd = [*_build_ssh_base(profile), script]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        return KeeneticTestResult(
            reachable=False,
            ssh_target=profile.ssh_target,
            port=profile.port,
            error="Таймаут SSH-подключения к роутеру Keenetic",
        )
    except OSError as exc:
        return KeeneticTestResult(
            reachable=False,
            ssh_target=profile.ssh_target,
            port=profile.port,
            error=str(exc),
        )

    if proc.returncode != 0:
        err = err_b.decode("utf-8", errors="replace").strip()
        return KeeneticTestResult(
            reachable=False,
            ssh_target=profile.ssh_target,
            port=profile.port,
            error=err or f"SSH вернул код {proc.returncode}",
        )

    parsed: dict[str, str] = {}
    for line in out_b.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()

    return KeeneticTestResult(
        reachable=True,
        ssh_target=profile.ssh_target,
        port=profile.port,
        configs_dir_exists=parsed.get("DIR_OK") == "yes",
        xkeen_installed=parsed.get("XKEEN") == "yes",
        opt_disk=parsed.get("DISK", ""),
    )


async def _write_remote_file(
    profile: KeeneticProfile,
    remote_path: str,
    content: str,
    timeout: float = 12.0,
) -> None:
    qpath = shlex.quote(remote_path)
    qtmp = shlex.quote(f"{remote_path}.vpspanel.tmp")
    cmd = [
        *_build_ssh_base(profile),
        f"cat > {qtmp} && mv {qtmp} {qpath}",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err_b = await asyncio.wait_for(
        proc.communicate(input=content.encode("utf-8")),
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            err_b.decode("utf-8", errors="replace").strip()
            or f"Не удалось записать {remote_path}"
        )


async def push_xkeen_configs(
    profile: KeeneticProfile,
    outbounds_json: str | None = None,
    routing_json: str | None = None,
    timeout: float = 20.0,
) -> KeeneticPushResult:
    """Safely backup existing XKeen JSON files, upload new ones atomically, and restart xkeen."""
    validate_keenetic_target(profile.ssh_target)
    files_to_push: list[tuple[str, str]] = []
    if outbounds_json is not None:
        json.loads(outbounds_json)  # validate JSON before touching router
        files_to_push.append(("04_outbounds.json", outbounds_json))
    if routing_json is not None:
        json.loads(routing_json)
        files_to_push.append(("05_routing.json", routing_json))

    if not files_to_push:
        return KeeneticPushResult(ok=False, error="Не выбраны файлы для отправки")

    backup_dir: str | None = None
    if profile.auto_backup:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bdir = f"{profile.configs_dir}/.vpspanel-backup-{ts}"
        qbdir = shlex.quote(bdir)
        qdir = shlex.quote(profile.configs_dir)
        backup_script = (
            f"mkdir -p {qdir} {qbdir} && "
            f"for f in 04_outbounds.json 05_routing.json; do "
            f"[ -f {qdir}/\"$f\" ] && cp -p {qdir}/\"$f\" {qbdir}/\"$f\" || true; "
            "done"
        )
        proc = await asyncio.create_subprocess_exec(
            *_build_ssh_base(profile),
            backup_script,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        if proc.returncode != 0:
            return KeeneticPushResult(
                ok=False,
                error=err_b.decode("utf-8", errors="replace").strip()
                or "Не удалось создать резервную копию на роутере",
            )
        backup_dir = bdir

    pushed: list[str] = []
    try:
        for filename, content in files_to_push:
            await _write_remote_file(
                profile,
                f"{profile.configs_dir}/{filename}",
                content,
                timeout=timeout,
            )
            pushed.append(filename)
    except Exception as exc:
        return KeeneticPushResult(
            ok=False,
            pushed_files=pushed,
            backup_dir=backup_dir,
            error=str(exc),
        )

    restart_output = ""
    if profile.restart_command != "none":
        proc = await asyncio.create_subprocess_exec(
            *_build_ssh_base(profile),
            profile.restart_command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        restart_output = (
            out_b.decode("utf-8", errors="replace").strip()
            or err_b.decode("utf-8", errors="replace").strip()
        )
        if proc.returncode != 0:
            return KeeneticPushResult(
                ok=False,
                pushed_files=pushed,
                backup_dir=backup_dir,
                restart_output=restart_output,
                error=f"Файлы записаны, но перезапуск XKeen завершился с кодом {proc.returncode}",
            )

    return KeeneticPushResult(
        ok=True,
        pushed_files=pushed,
        backup_dir=backup_dir,
        restart_output=restart_output or "OK",
    )
