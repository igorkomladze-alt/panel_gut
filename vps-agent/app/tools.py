from __future__ import annotations

import io
import json
import shutil
import socket
import ssl
import tarfile
import tempfile
import time
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.state import AgentState


DEFAULT_SNI_CANDIDATES: list[str] = [
    "www.microsoft.com",
    "www.apple.com",
    "www.cloudflare.com",
    "aws.amazon.com",
    "www.nvidia.com",
    "www.samsung.com",
    "dl.google.com",
    "www.intel.com",
    "www.oracle.com",
    "www.amd.com",
]


class SniProbeResult(BaseModel):
    domain: str
    ok: bool
    tls_version: str = ""
    alpn: str = ""
    rtt_ms: float | None = None
    issuer: str = ""
    error: str = ""


def probe_sni(domain: str, timeout: float = 3.0) -> SniProbeResult:
    clean = domain.strip().lower()
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_alpn_protocols(["h2", "http/1.1"])

    t0 = time.perf_counter()
    try:
        with socket.create_connection((clean, 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=clean) as ssock:
                rtt = round((time.perf_counter() - t0) * 1000.0, 1)
                cert = ssock.getpeercert() or {}
                issuer_parts = []
                for rdn in cert.get("issuer", ()):
                    for k, v in rdn:
                        if k in {"organizationName", "commonName"}:
                            issuer_parts.append(str(v))
                tls_ver = ssock.version() or ""
                alpn = ssock.selected_alpn_protocol() or ""
                return SniProbeResult(
                    domain=clean,
                    ok=(tls_ver == "TLSv1.3" and alpn == "h2"),
                    tls_version=tls_ver,
                    alpn=alpn,
                    rtt_ms=rtt,
                    issuer=", ".join(issuer_parts),
                )
    except Exception as exc:
        return SniProbeResult(domain=clean, ok=False, error=str(exc))


def scan_sni_candidates(extra_domains: list[str] | None = None) -> list[SniProbeResult]:
    domains: list[str] = []
    for d in DEFAULT_SNI_CANDIDATES + (extra_domains or []):
        clean = d.strip().lower()
        if clean and clean not in domains:
            domains.append(clean)
    results = [probe_sni(d) for d in domains[:16]]
    results.sort(key=lambda r: (not r.ok, r.rtt_ms if r.rtt_ms is not None else 99999.0))
    return results


def get_bbr_status() -> dict[str, object]:
    cc_path = Path("/proc/sys/net/ipv4/tcp_congestion_control")
    avail_path = Path("/proc/sys/net/ipv4/tcp_available_congestion_control")
    qdisc_path = Path("/proc/sys/net/core/default_qdisc")

    current = cc_path.read_text(encoding="utf-8").strip() if cc_path.is_file() else "unknown"
    available = (
        avail_path.read_text(encoding="utf-8").strip().split()
        if avail_path.is_file()
        else []
    )
    qdisc = qdisc_path.read_text(encoding="utf-8").strip() if qdisc_path.is_file() else "unknown"
    return {
        "enabled": current == "bbr",
        "current": current,
        "available": available,
        "default_qdisc": qdisc,
    }


MAX_BACKUP_ARCHIVE_BYTES = 50 * 1024 * 1024  # 50 MiB compressed
MAX_BACKUP_UNCOMPRESSED_BYTES = 200 * 1024 * 1024  # 200 MiB uncompressed
PRE_RESTORE_SNAPSHOT_NAME = ".pre_restore_snapshot.tar.gz"
EXCLUDED_BACKUP_ROOT_NAMES = {".agent_token", "agent.sock", PRE_RESTORE_SNAPSHOT_NAME}
EXCLUDED_BACKUP_SUBPATHS: tuple[tuple[str, ...], ...] = (
    ("adguard", "work"),
    ("letsencrypt", "accounts"),
    # Host-local SNI routes belong to this machine. An archive from another node,
    # or an older archive without the file, must not delete them.
    ("gateway", "extra_sni.json"),
)
# Restore keeps locally preserved excluded subpaths (ACME account, AdGuard work dir) in a staging
# directory with this name. It must never end up inside the data dir: archives and restore both
# skip it, so leftovers from older agents cannot leak excluded data into backups.
PRESERVED_STAGING_ROOT_NAME = "_preserved_subpaths"


def _is_excluded_backup_rel(rel: Path) -> bool:
    parts = rel.parts
    if not parts:
        return True
    if parts[0] in EXCLUDED_BACKUP_ROOT_NAMES or parts[0] == PRESERVED_STAGING_ROOT_NAME:
        return True
    if parts[0].startswith(".pre_restore"):
        return True
    for prefix in EXCLUDED_BACKUP_SUBPATHS:
        if len(parts) >= len(prefix) and parts[: len(prefix)] == prefix:
            return True
    return False


def create_backup_tar_gz(data_dir: Path) -> bytes:
    """Pack /opt/vpspanel/data into an in-memory tar.gz archive.

    Dereferences intra-tree symlinks (such as Let's Encrypt live/*.pem -> archive/)
    so restore_backup_tar_gz can safely unpack without permitting symlinks in archives.
    Excludes runtime secrets, DNS query logs, and ACME account keys.
    """
    root = Path(data_dir)
    root_resolved = root.resolve()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        if root.is_dir():
            for item in sorted(root.rglob("*")):
                if item.name.endswith(".tmp"):
                    continue
                rel = item.relative_to(root)
                if _is_excluded_backup_rel(rel):
                    continue
                if item.is_symlink():
                    try:
                        resolved = item.resolve(strict=True)
                    except OSError:
                        continue
                    if resolved != root_resolved and root_resolved not in resolved.parents:
                        continue
                    if resolved.is_file():
                        tar.add(resolved, arcname=str(rel), recursive=False)
                    continue
                tar.add(item, arcname=str(rel), recursive=False)
    return buf.getvalue()


def restore_backup_tar_gz(
    data_dir: Path,
    raw_bytes: bytes,
    *,
    require_state_json: bool = True,
) -> int:
    """Safely restore a tar.gz backup into data_dir, replacing stale files while preserving .agent_token."""
    if len(raw_bytes) > MAX_BACKUP_ARCHIVE_BYTES:
        raise ValueError(
            f"Архив бэкапа превышает допустимый размер ({MAX_BACKUP_ARCHIVE_BYTES // (1024 * 1024)} МБ)"
        )
    root = Path(data_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    preserve_names = set(EXCLUDED_BACKUP_ROOT_NAMES)
    restored = 0
    total_uncompressed = 0

    with tempfile.TemporaryDirectory(prefix="vpspanel-restore-") as tmp_dir:
        # Archive contents and locally preserved data live in separate directories, so copying the
        # staged archive back into the data dir can never drag the preserved copy along with it.
        staging = Path(tmp_dir).resolve() / "staging"
        preserved_root = Path(tmp_dir).resolve() / "preserved"
        skip_root_names = preserve_names | {PRESERVED_STAGING_ROOT_NAME}
        with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                if member.issym() or member.islnk():
                    raise ValueError(f"Симлинки в архиве бэкапа запрещены: {member.name}")
                target = (staging / member.name).resolve()
                if staging != target and staging not in target.parents:
                    raise ValueError(f"Недопустимый путь в архиве бэкапа: {member.name}")
            for member in members:
                target = (staging / member.name).resolve()
                rel_parts = target.relative_to(staging).parts if target != staging else ()
                if rel_parts and rel_parts[0] in skip_root_names:
                    continue
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = tar.extractfile(member)
                    if src is not None:
                        data = src.read()
                        total_uncompressed += len(data)
                        if total_uncompressed > MAX_BACKUP_UNCOMPRESSED_BYTES:
                            raise ValueError("Распакованный архив бэкапа превышает допустимый размер")
                        target.write_bytes(data)
                        restored += 1

        if restored == 0:
            raise ValueError("Архив бэкапа не содержит файлов")

        state_file = staging / "state.json"
        if require_state_json and not state_file.is_file():
            raise ValueError("В архиве бэкапа отсутствует обязательный файл state.json")
        if state_file.is_file():
            try:
                parsed = json.loads(state_file.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("state.json должен содержать JSON-объект")
                AgentState.model_validate(parsed)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Повреждённый state.json в архиве бэкапа: {exc}") from exc
            except ValidationError as exc:
                raise ValueError(
                    f"state.json не проходит проверку схемы ({exc.error_count()} ошибок)"
                ) from exc

        # Preserve local excluded subpaths (e.g., letsencrypt/accounts for certbot renew, adguard/work)
        # that are intentionally omitted from backup archives.
        preserved_rel_paths: list[Path] = []
        for prefix in EXCLUDED_BACKUP_SUBPATHS:
            rel_prefix = Path(*prefix)
            src_sub = root / rel_prefix
            if src_sub.exists() and not src_sub.is_symlink():
                dst_sub = preserved_root / rel_prefix
                dst_sub.parent.mkdir(parents=True, exist_ok=True)
                if src_sub.is_dir():
                    shutil.copytree(src_sub, dst_sub, symlinks=True)
                else:
                    shutil.copy2(src_sub, dst_sub)
                preserved_rel_paths.append(rel_prefix)

        # Remove stale files/directories in root (except preserved runtime files like .agent_token).
        # The in-progress restore snapshot lives in this directory and must survive the replacement.
        for existing in list(root.iterdir()):
            if existing.name in preserve_names or existing.name.startswith(".pre_restore"):
                continue
            if existing.is_dir() and not existing.is_symlink():
                shutil.rmtree(existing)
            else:
                existing.unlink()

        # Copy staged files into root (do not overwrite an existing preserved token file)
        for item in sorted(staging.rglob("*")):
            rel = item.relative_to(staging)
            dest = root / rel
            if len(rel.parts) == 1 and (
                rel.name in preserve_names or rel.name.startswith(".pre_restore")
            ) and dest.exists():
                continue
            if item.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            elif item.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest)

        # Restore locally preserved excluded subpaths (e.g. letsencrypt/accounts) if archive did not provide them
        for rel_prefix in preserved_rel_paths:
            src_saved = preserved_root / rel_prefix
            dst_restore = root / rel_prefix
            if dst_restore.exists():
                continue
            dst_restore.parent.mkdir(parents=True, exist_ok=True)
            if src_saved.is_dir():
                shutil.copytree(src_saved, dst_restore, symlinks=True)
            elif src_saved.is_file():
                shutil.copy2(src_saved, dst_restore)

    return restored
