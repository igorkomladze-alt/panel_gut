from __future__ import annotations

import json
import os
import random
import re
import secrets
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


XHTTP_PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]{1,127}\Z")
SAFE_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z")
SAFE_CLIENT_NAME_RE = re.compile(r"^[A-Za-z0-9А-Яа-яЁё _.-]{1,64}\Z")


def _validate_optional_hostname(value: str, field_name: str, *, allow_empty: bool = False) -> str:
    cleaned = value.strip().lower().rstrip(".")
    if not cleaned:
        if allow_empty:
            return ""
        raise ValueError(f"Поле {field_name} не может быть пустым")
    if not SAFE_HOSTNAME_RE.match(cleaned):
        raise ValueError(
            f"Недопустимое значение {field_name}: разрешены только латиница, цифры, точки и дефис"
        )
    return cleaned


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rand_awg_magic() -> int:
    return random.SystemRandom().randint(10_000_000, 2_000_000_000)


def _rand_high_udp_port() -> int:
    while True:
        port = random.SystemRandom().randint(30000, 55000)
        if port != 51820:
            return port


def _rand_awg_pad() -> int:
    return random.SystemRandom().randint(15, 45)


DecoyTemplateName = Literal[
    "random",
    "cloud-platform",
    "design-studio",
    "logistics-hub",
    "dev-journal",
    "status-page",
    "custom",
    "minimal-blog",
    "docs-landing",
]


class GatewayConfig(BaseModel):
    enabled: bool = True
    domain: str = ""
    self_steal: bool = True
    self_steal_active: bool = False
    decoy_template: DecoyTemplateName = "random"
    custom_decoy_html: str = ""
    # Decoy site for the panel-wide "unified subscription domain" (served by NGINX via SNI)
    unified_decoy_domain: str = ""
    unified_decoy_template: DecoyTemplateName = "random"
    unified_decoy_custom_html: str = ""
    reality_sni: str = "www.microsoft.com"
    xhttp_sni: str = "www.apple.com"
    xray_internal_port: int = 10443
    xray_xhttp_internal_port: int = 10444
    nginx_internal_port: int = 18080
    certbot_email: str = ""

    @field_validator("domain")
    @classmethod
    def _validate_domain(cls, v: str) -> str:
        return _validate_optional_hostname(v, "domain", allow_empty=True)

    @field_validator("unified_decoy_domain")
    @classmethod
    def _validate_unified_decoy_domain(cls, v: str) -> str:
        return _validate_optional_hostname(v, "unified_decoy_domain", allow_empty=True)

    @field_validator("reality_sni", "xhttp_sni")
    @classmethod
    def _validate_sni(cls, v: str) -> str:
        return _validate_optional_hostname(v, "sni", allow_empty=False)


class XrayConfig(BaseModel):
    enabled: bool = True
    listen_port: int = 10443
    xhttp_listen_port: int = 10444
    transport: Literal["tcp", "xhttp", "grpc"] = "xhttp"
    xhttp_mode: Literal["auto", "packet-up", "stream-up", "stream-one"] = "auto"
    path: str = Field(default_factory=lambda: f"/api/v2/sync-{secrets.token_hex(4)}")
    xhttp_padding_bytes: str = "100-1000"
    utls_fingerprint: Literal["chrome", "safari", "firefox"] = "firefox"
    block_bittorrent: bool = True
    block_ru_traffic: bool = False
    reality_sni: str = "www.microsoft.com"
    xhttp_sni: str = "www.apple.com"
    reality_private_key: str = ""
    reality_public_key: str = ""
    reality_short_id: str = Field(default_factory=lambda: secrets.token_hex(4))
    reality_max_time_diff: int = 60000
    keys_generated: bool = False
    enable_stats_api: bool = True
    stats_api_port: int = 10085
    enable_https_proxy: bool = False
    https_proxy_port: int = 18443
    cascade_bridge_uuid: str = ""

    @field_validator("reality_sni", "xhttp_sni")
    @classmethod
    def _validate_xray_sni(cls, v: str) -> str:
        return _validate_optional_hostname(v, "sni", allow_empty=False)

    @field_validator("path")
    @classmethod
    def validate_xhttp_path(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            cleaned = "/" + cleaned
        if not XHTTP_PATH_RE.match(cleaned):
            raise ValueError(
                "Недопустимый путь XHTTP: разрешены только '/', латиница, цифры, '-', '_', '.' без пробелов и спецсимволов"
            )
        return cleaned


class Hysteria2Config(BaseModel):
    enabled: bool = True
    mode: Literal["salamander_hopping", "http3_masquerade"] = "salamander_hopping"
    listen_port: int = Field(default_factory=_rand_high_udp_port)
    port_hopping: str = ""
    port_hopping_active: bool = False
    sni: str = "bing.com"
    insecure: bool = True
    pin_sha256: str = ""
    salamander_password: str = Field(default_factory=lambda: secrets.token_urlsafe(18))
    masquerade_url: str = "https://www.bing.com"
    traffic_stats_listen: str = "127.0.0.1:9999"
    traffic_stats_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(16))

    @field_validator("sni")
    @classmethod
    def _validate_hy2_sni(cls, v: str) -> str:
        return _validate_optional_hostname(v, "sni", allow_empty=False)

    @field_validator("port_hopping")
    @classmethod
    def validate_port_hopping(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ""
        m = re.match(r"^(\d{4,5})-(\d{4,5})\Z", cleaned)
        if not m:
            raise ValueError("port_hopping должен быть пустым или в формате 'start-end' (например 20000-20999)")
        start, end = int(m.group(1)), int(m.group(2))
        if not (1024 <= start < end <= 65535):
            raise ValueError("Диапазон port_hopping должен быть в пределах 1024–65535 и start < end")
        return cleaned


class AmneziaWGConfig(BaseModel):
    enabled: bool = True
    protocol_version: Literal["3.1", "1.5"] = "3.1"
    listen_port: int = Field(default_factory=_rand_high_udp_port)
    subnet: str = "10.90.0.0/24"
    server_ip: str = "10.90.0.1/24"
    dns: str = "1.1.1.1, 8.8.8.8"
    mtu: int = 1280
    server_private_key: str = ""
    server_public_key: str = ""
    header_protection_key: str = ""
    content_padding_addition: str = "10-50"
    random_trailers: bool = True
    disable_cookies: bool = False
    jc: int = 4
    jmin: int = 40
    jmax: int = 70
    s1: int = Field(default_factory=_rand_awg_pad)
    s2: int = 0
    s3: int = 0
    s4: int = 0
    h1: int = Field(default_factory=_rand_awg_magic)
    h2: int = Field(default_factory=_rand_awg_magic)
    h3: int = Field(default_factory=_rand_awg_magic)
    h4: int = Field(default_factory=_rand_awg_magic)
    awg2_mimicry: bool = False
    i1: str = ""

    @model_validator(mode="after")
    def _align_awg_padding(self) -> AmneziaWGConfig:
        # Per AmneziaWG 3.1 docs: with RandomTrailers enabled, S1-S4 should share the same value (>= 12).
        base = self.s1 if self.s1 >= 12 else _rand_awg_pad()
        self.s1 = base
        if self.s2 == 0:
            self.s2 = base
        if self.s3 == 0:
            self.s3 = base
        if self.s4 == 0:
            self.s4 = base
        return self


class WarpConfig(BaseModel):
    enabled: bool = False
    socks_port: int = 40000


class AdGuardConfig(BaseModel):
    enabled: bool = False
    dns_port: int = 5353
    web_port: int = 3000


class CascadeApplyConfig(BaseModel):
    enabled: bool = False
    cascade_id: str = ""
    cascade_name: str = ""
    inbound_tag: str = ""
    inbound_path: str = ""
    inbound_port: int = 0
    outbounds: list[dict[str, Any]] = Field(default_factory=list)
    routing_rules: list[dict[str, Any]] = Field(default_factory=list)
    observatory: dict[str, Any] | None = None
    balancers: list[dict[str, Any]] = Field(default_factory=list)


class StackConfig(BaseModel):
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    xray: XrayConfig = Field(default_factory=XrayConfig)
    hysteria2: Hysteria2Config = Field(default_factory=Hysteria2Config)
    amneziawg: AmneziaWGConfig = Field(default_factory=AmneziaWGConfig)
    warp: WarpConfig = Field(default_factory=WarpConfig)
    adguard: AdGuardConfig = Field(default_factory=AdGuardConfig)
    cascade: CascadeApplyConfig = Field(default_factory=CascadeApplyConfig)
    cascades: list[CascadeApplyConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _avoid_udp_port_collision(self) -> StackConfig:
        if self.amneziawg.listen_port == self.hysteria2.listen_port:
            while self.amneziawg.listen_port == self.hysteria2.listen_port:
                self.amneziawg.listen_port = _rand_high_udp_port()
        return self


DEFAULT_CLIENT_PROTOCOLS: tuple[str, ...] = (
    "vless_xhttp",
    "vless_vision",
    "hysteria2",
    "amneziawg",
)


class ClientRecord(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str = Field(..., min_length=1, max_length=64)
    sub_token: str = Field(default_factory=lambda: secrets.token_urlsafe(18))
    vless_uuid: str = Field(default_factory=lambda: str(uuid.uuid4()))
    hysteria2_password: str = Field(default_factory=lambda: secrets.token_urlsafe(16))
    use_warp: bool = False
    enabled_protocols: list[str] = Field(default_factory=lambda: list(DEFAULT_CLIENT_PROTOCOLS))
    awg_private_key: str = ""
    awg_public_key: str = ""
    awg_ip: str = ""
    awg_last_rx_bytes: int = 0
    awg_last_tx_bytes: int = 0
    enabled: bool = True
    expires_at: str | None = None
    traffic_limit_bytes: int = 0
    traffic_up_bytes: int = 0
    traffic_down_bytes: int = 0
    traffic_reset_epoch: int = 0
    last_seen_at: str | None = None
    online: bool = False
    notes: str = ""
    created_at: str = Field(default_factory=_utc_now)

    def is_currently_allowed(self) -> bool:
        if not self.enabled:
            return False
        if self.expires_at:
            try:
                exp = datetime.fromisoformat(self.expires_at)
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp <= datetime.now(timezone.utc):
                    return False
            except ValueError:
                return False
        if self.traffic_limit_bytes > 0 and (
            self.traffic_up_bytes + self.traffic_down_bytes >= self.traffic_limit_bytes
        ):
            return False
        return True

    def is_protocol_allowed(self, protocol: str) -> bool:
        return self.is_currently_allowed() and protocol in self.enabled_protocols


class AgentState(BaseModel):
    stack: StackConfig = Field(default_factory=StackConfig)
    clients: list[ClientRecord] = Field(default_factory=list)
    # accepted: newest client snapshot taken from the panel. applied: newest snapshot whose
    # services confirmed the change. A later request with a smaller revision is ignored.
    accepted_client_revision: int = 0
    applied_client_revision: int = 0


def _sanitize_hostname_or_default(value: Any, default: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        return default
    cleaned = value.strip().lower().rstrip(".")
    if not cleaned:
        return "" if allow_empty else default
    if SAFE_HOSTNAME_RE.match(cleaned):
        return cleaned
    return default


def _migrate_legacy_raw_state(raw: Any) -> Any:
    """Keep legacy state.json files loadable across agent upgrades without 500s (N10, P2)."""
    if not isinstance(raw, dict):
        return {}
    stack = raw.get("stack")
    if not isinstance(stack, dict):
        return raw

    gw = stack.get("gateway")
    if isinstance(gw, dict):
        if "domain" in gw:
            gw["domain"] = _sanitize_hostname_or_default(gw.get("domain"), "", allow_empty=True)
        if "reality_sni" in gw:
            gw["reality_sni"] = _sanitize_hostname_or_default(gw.get("reality_sni"), "www.microsoft.com")
        if "xhttp_sni" in gw:
            gw["xhttp_sni"] = _sanitize_hostname_or_default(gw.get("xhttp_sni"), "www.apple.com")

    xr = stack.get("xray")
    if isinstance(xr, dict):
        if "reality_sni" in xr:
            xr["reality_sni"] = _sanitize_hostname_or_default(xr.get("reality_sni"), "www.microsoft.com")
        if "xhttp_sni" in xr:
            xr["xhttp_sni"] = _sanitize_hostname_or_default(xr.get("xhttp_sni"), "www.apple.com")
        if xr.get("utls_fingerprint") not in {"chrome", "safari", "firefox"}:
            xr["utls_fingerprint"] = "firefox"
        raw_path = xr.get("path")
        if isinstance(raw_path, str):
            p = raw_path.strip()
            if p and not p.startswith("/"):
                p = "/" + p
            if not p or not XHTTP_PATH_RE.match(p):
                xr["path"] = f"/api/v2/sync-{secrets.token_hex(4)}"

    hy2 = stack.get("hysteria2")
    if isinstance(hy2, dict):
        if "sni" in hy2:
            hy2["sni"] = _sanitize_hostname_or_default(hy2.get("sni"), "bing.com")
        if hy2.get("mode") not in {"salamander_hopping", "http3_masquerade"}:
            hy2["mode"] = "salamander_hopping"
        raw_hop = hy2.get("port_hopping")
        if isinstance(raw_hop, str) and raw_hop.strip():
            m = re.match(r"^(\d{4,5})-(\d{4,5})\Z", raw_hop.strip())
            if not m or not (1024 <= int(m.group(1)) < int(m.group(2)) <= 65535):
                hy2["port_hopping"] = ""

    awg = stack.get("amneziawg")
    if isinstance(awg, dict):
        # P2: Existing servers created before AWG 3.1 have no protocol_version in state.json.
        # Preserve 1.5 so existing clients do not lose connectivity on agent upgrade.
        if "protocol_version" not in awg or awg.get("protocol_version") not in {"3.1", "1.5"}:
            awg["protocol_version"] = "1.5"

    return raw


class StateStore:
    """Atomic JSON persistence under /opt/vpspanel/data/state.json."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.state_file = self.data_dir / "state.json"
        self._lock = threading.RLock()

    def load(self) -> AgentState:
        with self._lock:
            if not self.state_file.is_file():
                state = AgentState()
                self.save(state)
                return state
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            migrated = _migrate_legacy_raw_state(raw)
            return AgentState.model_validate(migrated)

    def save(self, state: AgentState) -> None:
        with self._lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = self.state_file.with_suffix(".json.tmp")
            payload = state.model_dump_json(indent=2)
            tmp_path.write_text(payload + "\n", encoding="utf-8")
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.state_file)

    @contextmanager
    def transaction(self, *, save: bool = True) -> Iterator[AgentState]:
        """Hold store lock across the full read-modify-write cycle to prevent lost updates (N12)."""
        with self._lock:
            state = self.load()
            yield state
            if save:
                self.save(state)
