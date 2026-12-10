from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from app.ssh.safety import is_forbidden_host


class SSHHostEntry(BaseModel):
    alias: str
    hostname: str = ""
    user: str = ""
    port: int = 22
    blocked: bool = False
    blocked_reason: str = ""


def _has_wildcard(token: str) -> bool:
    return any(ch in token for ch in ("*", "?", "!"))


def list_ssh_aliases(config_path: Path) -> list[SSHHostEntry]:
    """Read-only extraction of Host aliases from ~/.ssh/config.

    Never reads private keys or IdentityFile contents.
    """
    path = Path(config_path).expanduser()
    if not path.is_file():
        return []

    entries: list[SSHHostEntry] = []
    current_aliases: list[str] = []
    current_meta: dict[str, str] = {}

    def flush() -> None:
        if not current_aliases:
            return
        hostname = current_meta.get("hostname", "")
        user = current_meta.get("user", "")
        port_raw = current_meta.get("port", "22")
        try:
            port = int(port_raw)
        except ValueError:
            port = 22
        for alias in current_aliases:
            reason = is_forbidden_host(alias) or is_forbidden_host(hostname)
            entries.append(
                SSHHostEntry(
                    alias=alias,
                    hostname=hostname,
                    user=user,
                    port=port,
                    blocked=bool(reason),
                    blocked_reason=reason or "",
                )
            )

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        # Strip inline comments outside quotes
        if "#" in line:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue

        parts = line.replace("=", " ", 1).split()
        if len(parts) < 2:
            continue

        key = parts[0].lower()
        values = parts[1:]

        if key == "host":
            flush()
            current_aliases = [v for v in values if not _has_wildcard(v)]
            current_meta = {}
        elif key == "match":
            flush()
            current_aliases = []
            current_meta = {}
        elif current_aliases and key in {"hostname", "user", "port"}:
            current_meta.setdefault(key, values[0])

    flush()

    seen: set[str] = set()
    unique_entries: list[SSHHostEntry] = []
    for entry in entries:
        if entry.alias not in seen:
            seen.add(entry.alias)
            unique_entries.append(entry)
    return unique_entries
