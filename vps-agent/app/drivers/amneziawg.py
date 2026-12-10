from __future__ import annotations

import base64
import secrets
import subprocess
from pathlib import Path
from typing import Any

from app.drivers.base import ServiceDriver
from app.state import AgentState, ClientRecord


def generate_wireguard_keypair() -> tuple[str, str]:
    """Generate standard Curve25519 WireGuard/AmneziaWG base64 (private, public) keypair via openssl."""
    priv_der = subprocess.run(
        ["openssl", "genpkey", "-algorithm", "X25519", "-outform", "DER"],
        capture_output=True,
        timeout=5,
        check=True,
    ).stdout
    # X25519 PKCS#8 DER ends with the 32-byte raw private key
    raw_priv = priv_der[-32:]

    pub_der = subprocess.run(
        ["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"],
        input=priv_der,
        capture_output=True,
        timeout=5,
        check=True,
    ).stdout
    # X25519 SubjectPublicKeyInfo DER ends with the 32-byte raw public key
    raw_pub = pub_der[-32:]
    return (
        base64.b64encode(raw_priv).decode("ascii"),
        base64.b64encode(raw_pub).decode("ascii"),
    )


def ensure_awg_keys(state: AgentState) -> bool:
    """Ensure server and all clients have Curve25519 keys, AWG 3.1 HeaderProtectionKey, and unique 10.90.0.x IPs."""
    changed = False
    awg = state.stack.amneziawg
    if not awg.server_private_key or not awg.server_public_key:
        awg.server_private_key, awg.server_public_key = generate_wireguard_keypair()
        changed = True

    if awg.protocol_version == "3.1":
        if not awg.header_protection_key:
            awg.header_protection_key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
            changed = True
        # AWG 3.1 HeaderProtectionKey requires S1..S4 >= 12
        for attr in ("s1", "s2", "s3", "s4"):
            if getattr(awg, attr) < 12:
                setattr(awg, attr, 15)
                changed = True

    used_ips = {c.awg_ip for c in state.clients if c.awg_ip}
    next_octet = 2
    for client in state.clients:
        if not client.awg_private_key or not client.awg_public_key:
            client.awg_private_key, client.awg_public_key = generate_wireguard_keypair()
            changed = True
        if not client.awg_ip:
            while f"10.90.0.{next_octet}/32" in used_ips and next_octet < 254:
                next_octet += 1
            client.awg_ip = f"10.90.0.{next_octet}/32"
            used_ips.add(client.awg_ip)
            next_octet += 1
            changed = True
    return changed


class AmneziaWGDriver(ServiceDriver):
    name = "amneziawg"
    title = "AmneziaWG 3.1 (amneziawg-go)"
    description = "Обфусцированный WireGuard 3.1 (HeaderProtectionKey, ContentPaddingAddition, S1–S4) с опцией совместимости 1.5."
    container_name = "vpspanel-amneziawg"

    def __init__(self, data_dir: Path, docker: Any) -> None:
        super().__init__(data_dir, docker)
        self._cached_engine_version: str | None = None

    def _detect_engine_version(self) -> str:
        if self._cached_engine_version is not None:
            return self._cached_engine_version
        res = self.docker._run(["exec", self.container_name, "amneziawg-go", "--version"], timeout=5)
        if res.returncode == 0 and res.stdout.strip():
            first_line = res.stdout.strip().splitlines()[0].strip()
            parts = first_line.split()
            ver = parts[-1] if len(parts) >= 2 else first_line
            self._cached_engine_version = ver
            return ver
        return ""

    def is_enabled(self, state: AgentState) -> bool:
        return state.stack.amneziawg.enabled

    def primary_config_path(self) -> Path:
        return self.data_dir / "amneziawg" / "awg0.conf"

    def details(self, state: AgentState) -> dict[str, Any]:
        awg = state.stack.amneziawg
        is_v3 = awg.protocol_version == "3.1"
        obfs_params: dict[str, Any] = {
            "Jc": awg.jc,
            "Jmin": awg.jmin,
            "Jmax": awg.jmax,
            "S1": awg.s1,
            "S2": awg.s2,
        }
        if is_v3:
            obfs_params.update(
                {
                    "S3": awg.s3,
                    "S4": awg.s4,
                    "HeaderProtectionKey": bool(awg.header_protection_key),
                    "ContentPaddingAddition": awg.content_padding_addition,
                    "RandomTrailers": awg.random_trailers,
                }
            )
        return {
            "protocol_version": awg.protocol_version,
            "engine_version": self._cached_engine_version or "amneziawg-go",
            "listen_port": awg.listen_port,
            "subnet": awg.subnet,
            "mtu": awg.mtu,
            "server_public_key": awg.server_public_key,
            "awg2_mimicry": awg.awg2_mimicry,
            "obfs_params": obfs_params,
        }

    def status(self, state: AgentState):
        st = super().status(state)
        proto = state.stack.amneziawg.protocol_version
        if st.running:
            ver = self._detect_engine_version()
            if ver:
                st.title = f"AmneziaWG {proto} ({ver})"
                st.details["engine_version"] = ver
            else:
                st.title = f"AmneziaWG {proto}"
        else:
            st.title = f"AmneziaWG {proto} (amneziawg-go)"
        return st

    def _obfs_interface_lines(self, state: AgentState, *, is_client: bool) -> list[str]:
        awg = state.stack.amneziawg
        if awg.protocol_version == "3.1":
            lines = [
                f"HeaderProtectionKey = {awg.header_protection_key}",
                f"ContentPaddingAddition = {awg.content_padding_addition}",
                f"Jc = {awg.jc}",
                f"Jmin = {awg.jmin}",
                f"Jmax = {awg.jmax}",
                f"S1 = {awg.s1}",
                f"S2 = {awg.s2}",
                f"S3 = {awg.s3}",
                f"S4 = {awg.s4}",
                "H1 = 1",
                "H2 = 2",
                "H3 = 3",
                "H4 = 4",
            ]
            if awg.random_trailers:
                lines.append("RandomTrailers = 1")
            if is_client and awg.disable_cookies:
                lines.append("DisableCookies = 1")
            return lines

        # Legacy 1.5 compatibility mode (e.g. older KeeneticOS < 5.1)
        lines = [
            f"Jc = {awg.jc}",
            f"Jmin = {awg.jmin}",
            f"Jmax = {awg.jmax}",
            f"S1 = {awg.s1}",
            f"S2 = {awg.s2}",
            f"H1 = {awg.h1}",
            f"H2 = {awg.h2}",
            f"H3 = {awg.h3}",
            f"H4 = {awg.h4}",
        ]
        if awg.awg2_mimicry and awg.i1:
            lines.append(f"I1 = {awg.i1}")
        return lines

    def render_client_conf(
        self,
        state: AgentState,
        client: ClientRecord,
        endpoint_host: str,
    ) -> str:
        awg = state.stack.amneziawg
        ensure_awg_keys(state)
        interface_lines = [
            "[Interface]",
            f"PrivateKey = {client.awg_private_key}",
            f"Address = {client.awg_ip}",
            f"DNS = {awg.dns}",
            f"MTU = {awg.mtu}",
            *self._obfs_interface_lines(state, is_client=True),
            "",
            "[Peer]",
            f"PublicKey = {awg.server_public_key}",
            f"Endpoint = {endpoint_host}:{awg.listen_port}",
            "AllowedIPs = 0.0.0.0/0, ::/0",
            "PersistentKeepalive = 25",
            "",
        ]
        return "\n".join(interface_lines)

    def render_configs(self, state: AgentState) -> dict[str, str]:
        ensure_awg_keys(state)
        awg = state.stack.amneziawg
        block_cidrs = (
            "127.0.0.0/8",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "169.254.0.0/16",
            "100.64.0.0/10",
        )
        post_up_blocks = "; ".join(
            f"iptables -C FORWARD -i %i -d {cidr} -j REJECT 2>/dev/null || iptables -I FORWARD 1 -i %i -d {cidr} -j REJECT"
            for cidr in block_cidrs
        )
        post_down_blocks = "; ".join(
            f"iptables -D FORWARD -i %i -d {cidr} -j REJECT 2>/dev/null || true"
            for cidr in block_cidrs
        )
        lines = [
            "[Interface]",
            f"Address = {awg.server_ip}",
            f"ListenPort = {awg.listen_port}",
            f"PrivateKey = {awg.server_private_key}",
            f"MTU = {awg.mtu}",
            *self._obfs_interface_lines(state, is_client=False),
            (
                "PostUp = sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || true; "
                "iptables -t nat -C POSTROUTING -s 10.90.0.0/24 -j MASQUERADE 2>/dev/null || "
                "iptables -t nat -A POSTROUTING -s 10.90.0.0/24 -j MASQUERADE; "
                "iptables -C FORWARD -i %i -j ACCEPT 2>/dev/null || iptables -I FORWARD 1 -i %i -j ACCEPT; "
                "iptables -C FORWARD -o %i -j ACCEPT 2>/dev/null || iptables -I FORWARD 1 -o %i -j ACCEPT; "
                f"{post_up_blocks}"
            ),
            (
                "PostDown = iptables -t nat -D POSTROUTING -s 10.90.0.0/24 -j MASQUERADE 2>/dev/null || true; "
                "iptables -D FORWARD -i %i -j ACCEPT 2>/dev/null || true; "
                "iptables -D FORWARD -o %i -j ACCEPT 2>/dev/null || true; "
                f"{post_down_blocks}"
            ),
            "",
        ]
        for client in state.clients:
            if not client.is_protocol_allowed("amneziawg") or not client.awg_public_key:
                continue
            lines.extend(
                [
                    f"# {client.name}",
                    "[Peer]",
                    f"PublicKey = {client.awg_public_key}",
                    f"AllowedIPs = {client.awg_ip}",
                    "",
                ]
            )

        rendered = "\n".join(lines).rstrip() + "\n"
        self._atomic_write(self.primary_config_path(), rendered, mode=0o600)
        return {"awg0.conf": rendered}
