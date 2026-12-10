from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import yaml

from app.docker_ctl import DockerController
from app.state import AgentState


XRAY_IMAGE = os.environ.get("VPSAGENT_XRAY_IMAGE", "ghcr.io/xtls/xray-core:26.11.9")
HYSTERIA_IMAGE = os.environ.get("VPSAGENT_HYSTERIA_IMAGE", "tobyxdd/hysteria:v2.14.0")
HAPROXY_IMAGE = os.environ.get("VPSAGENT_HAPROXY_IMAGE", "haproxy:3.0-alpine")
NGINX_IMAGE = os.environ.get("VPSAGENT_NGINX_IMAGE", "nginx:1.30.8-alpine")
CERTBOT_IMAGE = os.environ.get("VPSAGENT_CERTBOT_IMAGE", "certbot/certbot:v5.10.0")
AMNEZIAWG_IMAGE = os.environ.get("VPSAGENT_AMNEZIAWG_IMAGE", "amneziavpn/amneziawg-go:3.1.20261116")
WARP_IMAGE = os.environ.get("VPSAGENT_WARP_IMAGE", "caomingjun/warp:2026.9.3927.0-2.12.0")
ADGUARD_IMAGE = os.environ.get("VPSAGENT_ADGUARD_IMAGE", "adguard/adguardhome:v0.107.55")

DOMAIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+\Z")


def validate_domain(domain: str) -> str:
    cleaned = domain.strip().lower().rstrip(".")
    if not DOMAIN_RE.match(cleaned):
        raise ValueError(f"Некорректный домен: {domain}")
    return cleaned


def get_letsencrypt_cert_expiry_days(data_dir: Path, domain: str) -> int | None:
    """Return days remaining until Let's Encrypt cert expiry (negative if expired), or None if not a PEM cert."""
    if not domain or not domain.strip():
        return None
    clean = domain.strip().lower().rstrip(".")
    cert_path = Path(data_dir) / "letsencrypt" / "live" / clean / "fullchain.pem"
    if not cert_path.is_file():
        return None
    try:
        head = cert_path.read_text(encoding="utf-8", errors="ignore")[:128]
    except OSError:
        return None
    if "-----BEGIN CERTIFICATE-----" not in head:
        return None
    if shutil.which("openssl") is None:
        return None
    res = subprocess.run(
        ["openssl", "x509", "-enddate", "-noout", "-in", str(cert_path)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if res.returncode != 0:
        return None
    for line in res.stdout.splitlines():
        if line.startswith("notAfter="):
            raw_date = line.split("=", 1)[1].strip()
            for fmt in ("%b %d %H:%M:%S %Y %Z", "%b  %d %H:%M:%S %Y %Z"):
                try:
                    dt = datetime.strptime(raw_date, fmt).replace(tzinfo=timezone.utc)
                    delta = dt - datetime.now(timezone.utc)
                    return int(delta.total_seconds() // 86400)
                except ValueError:
                    continue
    return None


def has_letsencrypt_cert(data_dir: Path, domain: str, *, check_expiry: bool = True) -> bool:
    if not domain or not domain.strip():
        return False
    clean = domain.strip().lower().rstrip(".")
    live_dir = Path(data_dir) / "letsencrypt" / "live" / clean
    if not ((live_dir / "fullchain.pem").is_file() and (live_dir / "privkey.pem").is_file()):
        return False
    if check_expiry:
        days_left = get_letsencrypt_cert_expiry_days(data_dir, clean)
        if days_left is not None and days_left < 0:
            return False
    return True


def renew_letsencrypt_certs(
    data_dir: Path,
    host_data_dir: Path,
    docker: DockerController,
) -> tuple[bool, str]:
    """Run certbot renew via HTTP-01 webroot without downtime."""
    webroot = data_dir / "certbot-webroot"
    (webroot / ".well-known" / "acme-challenge").mkdir(parents=True, exist_ok=True)
    args = [
        "run",
        "--rm",
        "-v",
        f"{host_data_dir}/letsencrypt:/etc/letsencrypt",
        "-v",
        f"{host_data_dir}/certbot-webroot:/var/www/certbot",
        CERTBOT_IMAGE,
        "renew",
        "--webroot",
        "-w",
        "/var/www/certbot",
        "--non-interactive",
    ]
    res = docker._run(args, timeout=180)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Certbot renew failed").strip()
    return True, (res.stdout or "Проверка продления сертификатов выполнена").strip()


def apply_hysteria2_port_hopping(state: AgentState) -> tuple[bool, str]:
    """Apply real iptables UDP DNAT/REDIRECT rules for Hysteria2 port hopping.

    Returns (active, message). Only sets port_hopping_active=True when kernel NAT rules succeed.
    """
    hy2 = state.stack.hysteria2
    hy2.port_hopping_active = False

    if shutil.which("iptables") is None:
        return False, "iptables недоступен — port hopping отключён"

    # Flush previous tagged rules cleanly before re-applying
    list_res = subprocess.run(
        ["iptables", "-t", "nat", "-S", "PREROUTING"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if list_res.returncode == 0:
        for line in list_res.stdout.splitlines():
            if "vpspanel-hy2-hop" in line and line.startswith("-A "):
                del_args = ["iptables", "-t", "nat", "-D", *line[3:].split()]
                subprocess.run(del_args, capture_output=True, text=True, timeout=5, check=False)

    if not (hy2.enabled and hy2.mode == "salamander_hopping" and hy2.port_hopping):
        return False, "Port hopping выключен"

    m = re.match(r"^(\d{4,5})-(\d{4,5})\Z", hy2.port_hopping.strip())
    if not m:
        return False, "Некорректный диапазон port_hopping"
    port_range = f"{m.group(1)}:{m.group(2)}"

    add_res = subprocess.run(
        [
            "iptables",
            "-t",
            "nat",
            "-A",
            "PREROUTING",
            "-p",
            "udp",
            "--dport",
            port_range,
            "-m",
            "comment",
            "--comment",
            "vpspanel-hy2-hop",
            "-j",
            "REDIRECT",
            "--to-ports",
            str(hy2.listen_port),
        ],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if add_res.returncode != 0:
        return False, (add_res.stderr or add_res.stdout or "Ошибка iptables").strip()

    hy2.port_hopping_active = True
    return True, f"UDP {hy2.port_hopping} -> {hy2.listen_port} активен"


def ensure_letsencrypt_cert(
    domain: str,
    email: str,
    data_dir: Path,
    host_data_dir: Path,
    docker: DockerController,
) -> tuple[bool, str]:
    """Issue or renew Let's Encrypt TLS certificate via Certbot HTTP-01 webroot."""
    clean_domain = validate_domain(domain)
    (data_dir / "letsencrypt").mkdir(parents=True, exist_ok=True)
    webroot = data_dir / "certbot-webroot"
    (webroot / ".well-known" / "acme-challenge").mkdir(parents=True, exist_ok=True)
    os.chmod(webroot, 0o755)

    args = [
        "run",
        "--rm",
        "-v",
        f"{host_data_dir}/letsencrypt:/etc/letsencrypt",
        "-v",
        f"{host_data_dir}/certbot-webroot:/var/www/certbot",
        CERTBOT_IMAGE,
        "certonly",
        "--webroot",
        "-w",
        "/var/www/certbot",
        "-d",
        clean_domain,
        "--non-interactive",
        "--agree-tos",
        "--keep-until-expiring",
    ]
    clean_email = email.strip()
    if clean_email:
        args.extend(["--email", clean_email])
    else:
        args.append("--register-unsafely-without-email")

    res = docker._run(args, timeout=180)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Certbot failed").strip()
    if not has_letsencrypt_cert(data_dir, clean_domain):
        return False, "Certbot завершился без ошибки, но файлы сертификата не найдены"
    return True, (res.stdout or "Сертификат Let's Encrypt получен").strip()


def parse_x25519_output(output: str) -> tuple[str, str]:
    """Parse legacy ('Private key'/'Public key') and modern Xray ('PrivateKey'/'Password (PublicKey)') formats."""
    priv = ""
    pub = ""
    for line in output.splitlines():
        clean = line.strip()
        m_priv = re.match(r"^(?:Private\s*key|PrivateKey)\s*:\s*(\S+)", clean, re.IGNORECASE)
        if m_priv:
            priv = m_priv.group(1).strip()
            continue
        m_pub = re.match(
            r"^(?:Public\s*key|PublicKey|Password(?:\s*\([^)]*\))?)\s*:\s*(\S+)",
            clean,
            re.IGNORECASE,
        )
        if m_pub:
            pub = m_pub.group(1).strip()
            continue
    if not priv or not pub:
        raise RuntimeError("Не удалось разобрать вывод xray x25519 (неожиданный формат ключей)")
    return priv, pub


def ensure_reality_keys(state: AgentState, docker: DockerController) -> bool:
    """Generate real x25519 keypair via xray-core container if not yet generated."""
    xr = state.stack.xray
    if xr.keys_generated and xr.reality_private_key and xr.reality_public_key:
        return False

    res = docker._run(["run", "--rm", XRAY_IMAGE, "x25519"], timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"Ошибка генерации ключей xray x25519: {(res.stderr or res.stdout).strip()}")

    priv, pub = parse_x25519_output(res.stdout)
    xr.reality_private_key = priv
    xr.reality_public_key = pub
    xr.keys_generated = True
    return True


def get_cert_pin_sha256(cert_path: Path) -> str:
    """Compute SHA-256 certificate fingerprint in Hysteria2 pinSHA256 format (AA:BB:...)."""
    path = Path(cert_path)
    if not path.is_file() or shutil.which("openssl") is None:
        return ""
    res = subprocess.run(
        ["openssl", "x509", "-noout", "-fingerprint", "-sha256", "-in", str(path)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if res.returncode != 0:
        return ""
    for line in res.stdout.splitlines():
        if "=" in line:
            fp = line.split("=", 1)[1].strip().upper()
            if re.match(r"^[0-9A-F]{2}(?::[0-9A-F]{2}){31}\Z", fp):
                return fp
    return ""


def ensure_selfsigned_cert(data_dir: Path, common_name: str = "bing.com") -> tuple[Path, Path]:
    """Generate a self-signed ECDSA TLS certificate for Hysteria2 / NGINX fallback when no domain cert exists."""
    certs_dir = data_dir / "certs"
    certs_dir.mkdir(parents=True, exist_ok=True)
    cert_path = certs_dir / "selfsigned.crt"
    key_path = certs_dir / "selfsigned.key"
    if cert_path.is_file() and key_path.is_file():
        return cert_path, key_path

    safe_cn = re.sub(r"[^A-Za-z0-9.-]", "", common_name) or "bing.com"
    res = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "365",
            "-nodes",
            "-subj",
            f"/CN={safe_cn}",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Ошибка openssl при создании self-signed TLS: {res.stderr.strip()}")
    os.chmod(cert_path, 0o644)
    os.chmod(key_path, 0o600)
    return cert_path, key_path


def render_docker_compose(state: AgentState, data_dir: Path, host_data_dir: Path) -> Path:
    """Render docker-compose.yml for the Stage 1 stack using host_data_dir bind mounts."""
    hd = str(host_data_dir)
    (data_dir / "letsencrypt").mkdir(parents=True, exist_ok=True)
    (data_dir / "certbot-webroot").mkdir(parents=True, exist_ok=True)

    services: dict[str, object] = {}

    if state.stack.gateway.enabled:
        services["haproxy"] = {
            "image": HAPROXY_IMAGE,
            "container_name": "vpspanel-gateway-haproxy",
            "user": "0:0",
            "network_mode": "host",
            "restart": "unless-stopped",
            "volumes": [
                # Mount the directory, not the file. A replaced file keeps the old inode
                # visible inside a single-file bind mount.
                f"{hd}/gateway/haproxy.d:/usr/local/etc/haproxy:ro",
            ],
        }
        services["nginx"] = {
            "image": NGINX_IMAGE,
            "container_name": "vpspanel-gateway-nginx",
            "network_mode": "host",
            "restart": "unless-stopped",
            "volumes": [
                f"{hd}/gateway/nginx.d:/etc/nginx/conf.d:ro",
                f"{hd}/gateway/html:/usr/share/nginx/html:ro",
                f"{hd}/gateway/subs:/var/www/vpspanel-subs:ro",
                f"{hd}/certbot-webroot:/var/www/certbot:ro",
                f"{hd}/certs:/etc/vpspanel-certs:ro",
                f"{hd}/letsencrypt:/etc/letsencrypt:ro",
            ],
        }

    if state.stack.xray.enabled:
        services["xray"] = {
            "image": XRAY_IMAGE,
            "container_name": "vpspanel-xray",
            "user": "0:0",
            "network_mode": "host",
            "restart": "unless-stopped",
            "command": ["run", "-c", "/etc/xray/config.json"],
            "volumes": [
                f"{hd}/xray/config.json:/etc/xray/config.json:ro",
                f"{hd}/certs:/etc/vpspanel-certs:ro",
                f"{hd}/letsencrypt:/etc/letsencrypt:ro",
            ],
        }

    if state.stack.hysteria2.enabled:
        services["hysteria2"] = {
            "image": HYSTERIA_IMAGE,
            "container_name": "vpspanel-hysteria2",
            "network_mode": "host",
            "restart": "unless-stopped",
            "command": ["server", "-c", "/etc/hysteria/config.yaml"],
            "volumes": [
                f"{hd}/hysteria2/config.yaml:/etc/hysteria/config.yaml:ro",
                f"{hd}/certs:/etc/vpspanel-certs:ro",
                f"{hd}/letsencrypt:/etc/letsencrypt:ro",
            ],
        }

    if state.stack.amneziawg.enabled:
        services["amneziawg"] = {
            "image": AMNEZIAWG_IMAGE,
            "container_name": "vpspanel-amneziawg",
            "network_mode": "host",
            "restart": "unless-stopped",
            "cap_add": ["NET_ADMIN"],
            "devices": ["/dev/net/tun:/dev/net/tun"],
            "environment": [
                "WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go",
            ],
            "command": [
                "sh",
                "-c",
                (
                    "ip link delete awg0 2>/dev/null || true; "
                    "sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || true; "
                    "awg-quick up /etc/amnezia/amneziawg/awg0.conf && "
                    "trap 'awg-quick down /etc/amnezia/amneziawg/awg0.conf; exit 0' TERM INT; "
                    "while true; do sleep 30 & wait $!; done"
                ),
            ],
            "volumes": [
                f"{hd}/amneziawg/awg0.conf:/etc/amnezia/amneziawg/awg0.conf:ro",
            ],
        }

    if state.stack.warp.enabled:
        services["warp"] = {
            "image": WARP_IMAGE,
            "container_name": "vpspanel-warp",
            "restart": "unless-stopped",
            "cap_add": ["NET_ADMIN"],
            "devices": ["/dev/net/tun:/dev/net/tun"],
            "ports": [f"127.0.0.1:{state.stack.warp.socks_port}:1080"],
            "environment": ["WARP_SLEEP=2"],
            "volumes": [
                f"{hd}/warp/data:/var/lib/cloudflare-warp",
            ],
        }

    if state.stack.adguard.enabled:
        services["adguard"] = {
            "image": ADGUARD_IMAGE,
            "container_name": "vpspanel-adguard",
            "network_mode": "host",
            "restart": "unless-stopped",
            "volumes": [
                f"{hd}/adguard/work:/opt/adguardhome/work",
                f"{hd}/adguard/conf:/opt/adguardhome/conf",
            ],
        }

    compose_doc = {"services": services}
    compose_path = data_dir / "docker-compose.yml"
    compose_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = compose_path.with_suffix(".yml.tmp")
    tmp_path.write_text(yaml.safe_dump(compose_doc, sort_keys=False), encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, compose_path)
    return compose_path


def deploy_compose_stack(compose_path: Path, docker: DockerController) -> tuple[bool, str]:
    res = docker._run(
        [
            "compose",
            "-p",
            "vpspanel-stack",
            "-f",
            str(compose_path),
            "up",
            "-d",
            "--remove-orphans",
            "--force-recreate",
        ],
        timeout=180,
    )
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "docker compose up failed").strip()
    return True, (res.stdout or res.stderr or "Стек запущен").strip()


def mounted_file_matches(
    docker: DockerController,
    container: str,
    host_file: Path,
    container_path: str,
) -> tuple[bool, str]:
    """Return whether the container sees the same bytes as the host file.

    A single-file bind mount keeps showing the inode from container start, so a
    successful nginx -t can describe the previous configuration.
    """
    if not host_file.is_file():
        return False, "файл конфигурации ещё не записан"
    expected = hashlib.sha256(host_file.read_bytes()).hexdigest()
    proc = docker._run(["exec", container, "sha256sum", container_path], timeout=5)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "sha256sum failed").strip()[:200]
        return False, f"контейнер не видит {container_path}: {err}"
    seen = (proc.stdout or "").split()
    if not seen or seen[0] != expected:
        return False, "контейнер читает прежний файл конфигурации"
    return True, "ok"
