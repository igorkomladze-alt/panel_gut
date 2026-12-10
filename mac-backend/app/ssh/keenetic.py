from __future__ import annotations

import asyncio
import json
import re
import shlex
from datetime import datetime, timezone

from app.db.models import KeeneticProfile, KeeneticPushResult, KeeneticTestResult, RouterCore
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
    script = _probe_script(profile.configs_dir)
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

    core = parsed.get("CORE", "none")
    active_core: RouterCore = core if core in {"xray", "mihomo", "none"} else "none"
    return KeeneticTestResult(
        reachable=True,
        ssh_target=profile.ssh_target,
        port=profile.port,
        configs_dir_exists=parsed.get("DIR_OK") == "yes",
        xkeen_installed=parsed.get("XKEEN") == "yes",
        active_core=active_core,
        opt_disk=parsed.get("DISK", ""),
    )


def _probe_script(configs_dir: str) -> str:
    """Read-only probe: catalog, XKeen, and which core is actually running."""
    qdir = shlex.quote(configs_dir)
    return (
        f"DIR_OK=$([ -d {qdir} ] && echo yes || echo no); "
        "XKEEN=$(command -v xkeen >/dev/null 2>&1 && echo yes || echo no); "
        "DISK=$(df -h /opt 2>/dev/null | awk 'NR==2 {print $3\"/\"$2\" (\"$5\")\"}'); "
        "HAS_MIHOMO=no; HAS_XRAY=no; "
        "if ps 2>/dev/null | grep -Eq '[m]ihomo|[c]lash-meta'; then HAS_MIHOMO=yes; fi; "
        "if ps 2>/dev/null | grep -Eq '[x]ray|[x]keen'; then HAS_XRAY=yes; fi; "
        "CORE=none; "
        'if [ "$HAS_MIHOMO" = yes ] && [ "$HAS_XRAY" = yes ]; then CORE=none; '
        'elif [ "$HAS_XRAY" = yes ]; then CORE=xray; '
        'elif [ "$HAS_MIHOMO" = yes ]; then CORE=mihomo; '
        "else "
        "BIN_X=no; BIN_M=no; "
        "if command -v xkeen >/dev/null 2>&1 || command -v xray >/dev/null 2>&1; then BIN_X=yes; fi; "
        "if command -v mihomo >/dev/null 2>&1; then BIN_M=yes; fi; "
        'if [ "$BIN_X" = yes ] && [ "$BIN_M" = yes ]; then CORE=none; '
        'elif [ "$BIN_X" = yes ]; then CORE=xray; '
        'elif [ "$BIN_M" = yes ]; then CORE=mihomo; fi; fi; '
        "printf 'DIR_OK=%s\\nXKEEN=%s\\nDISK=%s\\nCORE=%s\\n' "
        '"$DIR_OK" "$XKEEN" "$DISK" "$CORE"'
    )


_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _quote_config_name(name: str) -> str:
    if not _REMOTE_NAME_RE.fullmatch(name):
        raise ValueError("Некорректное имя файла на роутере")
    return shlex.quote(name)


def _backup_remote_script(configs_dir: str, backup_dir: str, names: list[str]) -> str:
    qdir = shlex.quote(configs_dir)
    qbdir = shlex.quote(backup_dir)
    lines = [f"mkdir -p {qdir} {qbdir} || exit 1"]
    for name in names:
        qname = _quote_config_name(name)
        lines.append(
            f"if [ -f {qdir}/{qname} ]; then "
            f"cp -p {qdir}/{qname} {qbdir}/{qname} || exit 1; "
            f"printf 'BACKED=%s\\n' {qname}; "
            f"else printf 'ABSENT=%s\\n' {qname}; fi"
        )
    return "; ".join(lines)


def _restore_remote_script(
    configs_dir: str,
    backup_dir: str,
    names: list[str],
    backed: set[str],
) -> str:
    qdir = shlex.quote(configs_dir)
    qbdir = shlex.quote(backup_dir)
    lines: list[str] = []
    for name in names:
        qname = _quote_config_name(name)
        if name in backed:
            lines.append(f"cp -p {qbdir}/{qname} {qdir}/{qname} || exit 1")
        else:
            lines.append(f"rm -f {qdir}/{qname} || exit 1")
    return "; ".join(lines)


def _parse_backup_report(stdout: str, names: list[str]) -> tuple[set[str], set[str]] | None:
    backed: set[str] = set()
    absent: set[str] = set()
    for line in stdout.splitlines():
        if line.startswith("BACKED="):
            backed.add(line.split("=", 1)[1].strip())
        elif line.startswith("ABSENT="):
            absent.add(line.split("=", 1)[1].strip())
    if any(name not in backed and name not in absent for name in names):
        return None
    if backed & absent:
        return None
    return backed, absent


async def _ssh_exec(
    profile: KeeneticProfile,
    remote_command: str,
    timeout: float,
    stdin: bytes | None = None,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *_build_ssh_base(profile),
        remote_command,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await asyncio.wait_for(proc.communicate(input=stdin), timeout=timeout)
    code = proc.returncode if proc.returncode is not None else 1
    return (
        code,
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


async def _write_remote_file(
    profile: KeeneticProfile,
    remote_path: str,
    content: str,
    timeout: float = 12.0,
) -> None:
    qpath = shlex.quote(remote_path)
    qtmp = shlex.quote(f"{remote_path}.vpspanel.tmp")
    code, _, err = await _ssh_exec(
        profile,
        f"cat > {qtmp} && mv {qtmp} {qpath}",
        timeout,
        stdin=content.encode("utf-8"),
    )
    if code != 0:
        raise RuntimeError(err.strip() or f"Не удалось записать {remote_path}")


def _xkeen_running_script() -> str:
    """Read-only: whether an Xray or XKeen process is running, not merely installed."""
    return (
        "if ps 2>/dev/null | grep -Eq '[x]ray|[x]keen'; then "
        "printf 'RUNNING=yes\\n'; else printf 'RUNNING=no\\n'; fi"
    )


async def _xkeen_is_running(profile: KeeneticProfile, timeout: float) -> bool:
    try:
        code, out, _err = await _ssh_exec(profile, _xkeen_running_script(), timeout)
    except (TimeoutError, OSError):
        return False
    if code != 0:
        return False
    return any(line.strip() == "RUNNING=yes" for line in out.splitlines())


async def _restart_and_confirm_xkeen(profile: KeeneticProfile, timeout: float) -> str | None:
    """Start XKeen again and confirm the process. None means it is running."""
    if profile.restart_command == "none":
        return None
    try:
        code, _out, _err = await _ssh_exec(profile, profile.restart_command, timeout)
    except TimeoutError:
        return "XKeen после отката не запустился."
    except OSError as exc:
        return f"XKeen после отката не запустился: {exc}."
    if code != 0 or not await _xkeen_is_running(profile, timeout):
        return "XKeen после отката не запустился."
    return None


async def _restore_replaced(
    profile: KeeneticProfile,
    backup_dir: str,
    names: list[str],
    backed: set[str],
    timeout: float,
) -> str | None:
    if not names:
        return None
    script = _restore_remote_script(profile.configs_dir, backup_dir, names, backed)
    try:
        code, _, err = await _ssh_exec(profile, script, timeout)
    except TimeoutError:
        return "таймаут отката"
    except OSError as exc:
        return str(exc)
    if code != 0:
        return err.strip() or f"код {code}"
    return None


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

    names = [name for name, _content in files_to_push]
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = f"{profile.configs_dir}/.vpspanel-backup-{ts}"
    backup_script = _backup_remote_script(profile.configs_dir, backup_dir, names)
    try:
        backup_code, backup_out, backup_err = await _ssh_exec(profile, backup_script, timeout)
    except TimeoutError:
        return KeeneticPushResult(
            ok=False,
            error="Таймаут резервной копии. Файлы на роутере не менялись.",
        )
    except OSError as exc:
        return KeeneticPushResult(ok=False, error=str(exc))
    if backup_code != 0 or "|| true" in backup_script:
        return KeeneticPushResult(
            ok=False,
            error=backup_err.strip() or "Не удалось создать резервную копию на роутере",
        )
    parsed_backup = _parse_backup_report(backup_out, names)
    if parsed_backup is None:
        return KeeneticPushResult(
            ok=False,
            backup_dir=backup_dir,
            error="Резервная копия не подтвердила каждый файл. Отправка остановлена.",
        )
    backed, _absent = parsed_backup

    async def rollback(written: list[str], reason: str) -> KeeneticPushResult:
        restore_error = await _restore_replaced(
            profile, backup_dir, written, backed, timeout
        )
        if restore_error:
            error = f"{reason} Откат не выполнен: {restore_error}"
        elif written:
            xkeen_error = await _restart_and_confirm_xkeen(profile, timeout)
            if xkeen_error:
                error = f"{reason} Уже заменённый файл возвращён. {xkeen_error}"
            else:
                error = f"{reason} Уже заменённый файл возвращён."
        else:
            error = reason
        return KeeneticPushResult(
            ok=False,
            pushed_files=[],
            backup_dir=backup_dir,
            error=error,
        )

    try:
        probed = await test_keenetic_connection(profile, timeout=timeout)
    except TimeoutError:
        return KeeneticPushResult(
            ok=False,
            backup_dir=backup_dir,
            error="Повторная проверка ядра не ответила. Запись остановлена.",
        )
    except OSError as exc:
        return KeeneticPushResult(ok=False, backup_dir=backup_dir, error=str(exc))
    if not probed.reachable or probed.active_core != "xray":
        found = probed.active_core if probed.reachable else "недоступно"
        return KeeneticPushResult(
            ok=False,
            backup_dir=backup_dir,
            error=f"Ядро роутера не совпадает ({found}). Запись JSON для Xray остановлена.",
        )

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
        return await rollback(pushed, f"Запись не завершена: {exc}.")

    restart_output = ""
    if profile.restart_command != "none":
        try:
            code, out, err = await _ssh_exec(profile, profile.restart_command, timeout)
        except TimeoutError:
            return await rollback(pushed, "Перезапуск не ответил вовремя.")
        except OSError as exc:
            return await rollback(pushed, f"Перезапуск не запущен: {exc}.")
        restart_output = out.strip() or err.strip()
        if code != 0:
            return await rollback(
                pushed,
                f"Перезапуск завершился с кодом {code}.",
            )

    reported_backup = backup_dir if profile.auto_backup else None
    if not profile.auto_backup:
        cleanup = f"rm -rf {shlex.quote(backup_dir)}"
        try:
            await _ssh_exec(profile, cleanup, timeout)
        except (TimeoutError, OSError):
            reported_backup = backup_dir
    return KeeneticPushResult(
        ok=True,
        pushed_files=pushed,
        backup_dir=reported_backup,
        restart_output=restart_output or "OK",
    )
