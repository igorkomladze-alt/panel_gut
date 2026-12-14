from __future__ import annotations

import ipaddress
import json
import re
import socket
from pathlib import Path

# Personal addresses are not part of the published program. The owner keeps them in
# a private protected-hosts.json next to the panel database. A missing file blocks nothing.


class ForbiddenTargetError(ValueError):
    """Raised when an operation attempts to target a host from the local protected list."""


_ALIAS_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ProtectedHosts:
    def __init__(
        self,
        *,
        forbidden_ips: frozenset[str],
        forbidden_domains: tuple[str, ...],
        forbidden_aliases: frozenset[str],
        shared_hosts: frozenset[str],
        shared_project_domains: tuple[str, ...],
        error: str = "",
    ) -> None:
        self.forbidden_ips = forbidden_ips
        self.forbidden_domains = forbidden_domains
        self.forbidden_aliases = forbidden_aliases
        self.shared_hosts = shared_hosts
        self.shared_project_domains = shared_project_domains
        self.error = error

    @classmethod
    def empty(cls) -> ProtectedHosts:
        return cls(
            forbidden_ips=frozenset(),
            forbidden_domains=(),
            forbidden_aliases=frozenset(),
            shared_hosts=frozenset(),
            shared_project_domains=(),
        )


_HOSTS = ProtectedHosts.empty()

# Operations that change a shared edge, not only the VPN containers.
LD_EDGE_OPERATIONS: frozenset[str] = frozenset(
    {
        "clean_stack",
        "clean_vps",
        "restore",
        "deploy",
        "tls",
        "decoy",
        "apply_sni",
        "gateway",
        "stealth",
        "harden",
        "ufw",
        "ssh_port",
        "bbr",
    }
)


def _string_list(raw: object, key: str) -> list[str]:
    if not isinstance(raw, dict):
        raise ValueError("корень файла должен быть объектом")
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"поле {key} должно быть списком строк")
    return [item.strip().lower().rstrip(".") for item in value if item.strip()]


def load_protected_hosts(path: Path | None) -> ProtectedHosts:
    """Load the local list. A missing file is an empty list, a broken file blocks every target."""
    if path is None or not path.is_file():
        return ProtectedHosts.empty()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        ips = []
        for item in _string_list(raw, "forbidden_ips"):
            normalized = _normalize_ip_candidate(item) or item
            ips.append(normalized)
        shared = []
        for item in _string_list(raw, "shared_hosts"):
            shared.append(_normalize_ip_candidate(item) or item)
        return ProtectedHosts(
            forbidden_ips=frozenset(ips),
            forbidden_domains=tuple(_string_list(raw, "forbidden_domains")),
            forbidden_aliases=frozenset(_string_list(raw, "forbidden_aliases")),
            shared_hosts=frozenset(shared),
            shared_project_domains=tuple(_string_list(raw, "shared_project_domains")),
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return ProtectedHosts(
            forbidden_ips=frozenset(),
            forbidden_domains=(),
            forbidden_aliases=frozenset(),
            shared_hosts=frozenset(),
            shared_project_domains=(),
            error=f"Файл защищённых хостов не читается ({exc}). Операция отклонена.",
        )


def configure_protected_hosts(path: Path | None, *, required: bool = False) -> None:
    global _HOSTS
    profile = load_protected_hosts(path)
    if required and (profile.error or not any((
        profile.forbidden_ips, profile.forbidden_domains, profile.forbidden_aliases,
        profile.shared_hosts, profile.shared_project_domains,
    ))):
        raise RuntimeError("Нужен корректный непустой профиль protected-hosts.json.")
    _HOSTS = profile


def current_protected_hosts() -> ProtectedHosts:
    return _HOSTS


def _normalize_ip_candidate(clean: str) -> str | None:
    """Normalize IPv4/IPv6, IPv4-mapped IPv6, integer, hex, and octal IPv4 forms."""
    unwrapped = clean[1:-1] if clean.startswith("[") and clean.endswith("]") else clean
    if not unwrapped:
        return None
    try:
        ip_obj = ipaddress.ip_address(unwrapped)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            return str(ip_obj.ipv4_mapped)
        return str(ip_obj)
    except ValueError:
        pass

    if re.match(r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}\Z", unwrapped):
        try:
            packed = socket.inet_aton(unwrapped)
            return socket.inet_ntoa(packed)
        except OSError:
            pass
    return None


def _matches_domain(clean: str, domains: tuple[str, ...]) -> str | None:
    for domain in domains:
        if clean == domain or clean.endswith("." + domain):
            return domain
    return None


def is_forbidden_host(value: str) -> str | None:
    """Check an IP, hostname, domain, or alias against the local protected list."""
    if _HOSTS.error:
        return _HOSTS.error
    clean = value.strip().lower().rstrip(".")
    if not clean:
        return None
    normalized_ip = _normalize_ip_candidate(clean)
    if clean in _HOSTS.forbidden_ips or (normalized_ip and normalized_ip in _HOSTS.forbidden_ips):
        shown = normalized_ip or clean
        return f"Адрес {shown} есть в локальном списке защищённых хостов и запрещён для панели."
    if clean in _HOSTS.forbidden_aliases:
        return f"Алиас {clean} есть в локальном списке защищённых хостов и запрещён для панели."
    domain = _matches_domain(clean, _HOSTS.forbidden_domains)
    if domain:
        return f"Домен {clean} есть в локальном списке защищённых хостов ({domain}) и запрещён для панели."
    return None


def resolve_ssh_alias_hostname(
    ssh_alias: str,
    ssh_config_path: Path | None = None,
) -> str:
    """Resolve effective HostName for an SSH alias via `ssh -G` without connecting."""
    import subprocess

    alias = ssh_alias.strip()
    if not alias or not _ALIAS_RE.match(alias):
        return ""
    cmd = ["ssh", "-G"]
    if ssh_config_path is not None:
        expanded = Path(ssh_config_path).expanduser()
        if expanded.is_file():
            cmd.extend(["-F", str(expanded)])
    cmd.append(alias)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "hostname":
            return parts[1].strip()
    return ""


def check_target_allowed(
    *,
    ssh_alias: str = "",
    host: str = "",
    domain: str = "",
    ssh_config_path: Path | None = None,
) -> str | None:
    """Return a human-readable block reason if any target attribute hits the local list."""
    for candidate in (ssh_alias, host, domain):
        reason = is_forbidden_host(candidate)
        if reason:
            return reason

    if ssh_alias.strip():
        resolved = resolve_ssh_alias_hostname(ssh_alias, ssh_config_path=ssh_config_path)
        if resolved:
            reason = is_forbidden_host(resolved)
            if reason:
                return f"SSH-алиас '{ssh_alias}' ведёт на {resolved}: {reason}"
    return None


def is_ld_project_name(value: str) -> bool:
    """True when the name belongs to a project domain from the local shared-host list."""
    if _HOSTS.error:
        return True
    clean = value.strip().lower().rstrip(".")
    if not clean:
        return False
    return _matches_domain(clean, _HOSTS.shared_project_domains) is not None


def is_shared_ld_host(value: str) -> bool:
    if _HOSTS.error:
        return True
    clean = value.strip().lower().rstrip(".")
    if not clean:
        return False
    if clean in _HOSTS.shared_hosts:
        return True
    normalized = _normalize_ip_candidate(clean)
    return bool(normalized and normalized in _HOSTS.shared_hosts)


def resolve_ssh_target(
    ssh_alias: str,
    ssh_config_path: Path | None = None,
) -> tuple[str, str]:
    """Return ``(status, hostname)``.

    ``status`` is ``resolved`` only when ``ssh -G`` printed a hostname.
    A failure, timeout or empty answer is ``uncertain``.
    """
    alias = ssh_alias.strip()
    if not alias or not _ALIAS_RE.match(alias):
        return "uncertain", ""
    hostname = resolve_ssh_alias_hostname(alias, ssh_config_path=ssh_config_path)
    if not hostname:
        return "uncertain", ""
    return "resolved", hostname


def assert_ld_operation_allowed(
    operation: str,
    *,
    ssh_alias: str = "",
    host: str = "",
    domain: str = "",
    ssh_config_path: Path | None = None,
    requested_name: str = "",
) -> None:
    """Refuse an edge operation on a host the owner marked as shared.

    With an empty local list this check does nothing. VPN-only operations are not
    in ``LD_EDGE_OPERATIONS`` and pass through even for a shared host.
    """
    if _HOSTS.error:
        raise ForbiddenTargetError(_HOSTS.error)
    if not _HOSTS.shared_hosts and not _HOSTS.shared_project_domains:
        return
    if requested_name and is_ld_project_name(requested_name):
        raise ForbiddenTargetError(
            f"Имя {requested_name.strip()} принадлежит проектам из локального списка общих хостов. "
            "Панель не выпускает для него сертификат и не записывает его в шлюз."
        )
    if operation not in LD_EDGE_OPERATIONS:
        return
    status, resolved = resolve_ssh_target(ssh_alias, ssh_config_path=ssh_config_path)
    if status != "resolved":
        raise ForbiddenTargetError(
            "ssh -G не определил цель. Операция, которая может задеть общий шлюз "
            "из локального списка, отклонена."
        )
    shared = is_shared_ld_host(resolved) or is_shared_ld_host(host) or is_shared_ld_host(domain)
    if not shared:
        return
    raise ForbiddenTargetError(
        "На этом общем хосте операция меняет общий шлюз 80/443 или окружение соседних проектов "
        f"({operation}) и отклонена. Синхронизация клиентов VPN, их подписки, "
        "обновление контейнера vps-agent и перезапуск xray, hysteria2, amneziawg, "
        "warp и adguard по-прежнему доступны."
    )


def assert_target_allowed(
    *,
    ssh_alias: str = "",
    host: str = "",
    domain: str = "",
    ssh_config_path: Path | None = None,
) -> None:
    reason = check_target_allowed(
        ssh_alias=ssh_alias,
        host=host,
        domain=domain,
        ssh_config_path=ssh_config_path,
    )
    if reason:
        raise ForbiddenTargetError(reason)
