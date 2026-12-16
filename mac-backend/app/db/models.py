from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


SSH_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
CLIENT_NAME_RE = re.compile(r"^[A-Za-z0-9А-Яа-яЁё _.-]{1,64}\Z")


def validate_ssh_alias(value: str) -> str:
    cleaned = value.strip()
    if not SSH_ALIAS_RE.match(cleaned):
        raise ValueError(
            "SSH-алиас должен начинаться с буквы/цифры и содержать только A-Z, a-z, 0-9, '.', '_', '-'"
        )
    return cleaned


def validate_client_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or not CLIENT_NAME_RE.match(cleaned):
        raise ValueError(
            "Имя клиента может содержать только буквы, цифры, пробел, '.', '_' и '-' (без '@', переносов строк и спецсимволов)"
        )
    return cleaned


class TunnelStatus(BaseModel):
    server_id: str
    state: Literal["disconnected", "connecting", "connected", "error"] = "disconnected"
    local_port: int | None = None
    remote_port: int = 7777
    pid: int | None = None
    agent_healthy: bool = False
    last_error: str | None = None


class ServerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    ssh_alias: str = Field(..., min_length=1, max_length=64)
    host: str = Field(default="", max_length=255)
    domain: str = Field(default="", max_length=255)
    country_code: str = Field(default="", max_length=8)
    country_flag: str = Field(default="", max_length=16)
    agent_port: int = Field(default=7777, ge=1024, le=65535)
    tags: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=1000)

    @field_validator("ssh_alias")
    @classmethod
    def _check_alias(cls, v: str) -> str:
        return validate_ssh_alias(v)


class ServerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    ssh_alias: str | None = Field(default=None, min_length=1, max_length=64)
    host: str | None = Field(default=None, max_length=255)
    domain: str | None = Field(default=None, max_length=255)
    country_code: str | None = Field(default=None, max_length=8)
    country_flag: str | None = Field(default=None, max_length=16)
    agent_port: int | None = Field(default=None, ge=1024, le=65535)
    tags: list[str] | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("ssh_alias")
    @classmethod
    def _check_alias(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_ssh_alias(v)


class ClientSyncStage(BaseModel):
    needs_sync: bool
    last_synced_at: str | None = None
    last_error: str = ""


class ServerRead(BaseModel):
    id: str
    name: str
    ssh_alias: str
    host: str
    domain: str
    country_code: str = ""
    country_flag: str = ""
    agent_port: int
    tags: list[str]
    notes: str
    created_at: str
    updated_at: str
    tunnel: TunnelStatus | None = None
    client_sync: ClientSyncStage | None = None


ClientStatusLiteral = Literal["active", "disabled", "expired", "quota_exceeded"]
ClientProtocolLiteral = Literal["vless_xhttp", "vless_vision", "hysteria2", "amneziawg"]
ALL_CLIENT_PROTOCOLS: list[ClientProtocolLiteral] = [
    "vless_xhttp",
    "vless_vision",
    "hysteria2",
    "amneziawg",
]


class ClientCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    tg_id: str | None = Field(default=None, max_length=32)
    duration_days: int | None = Field(default=30, ge=0, le=3650)
    traffic_limit_gb: float = Field(default=0, ge=0, le=100000)
    max_devices: int = Field(default=0, ge=0, le=50)
    use_warp: bool = False
    enabled_protocols: list[ClientProtocolLiteral] = Field(
        default_factory=lambda: list(ALL_CLIENT_PROTOCOLS)
    )
    multi_server_enabled: bool = True
    server_protocols: dict[str, list[ClientProtocolLiteral]] = Field(default_factory=dict)
    payment_note: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return validate_client_name(v)


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    tg_id: str | None = Field(default=None, max_length=32)
    enabled: bool | None = None
    use_warp: bool | None = None
    enabled_protocols: list[ClientProtocolLiteral] | None = None
    multi_server_enabled: bool | None = None
    server_protocols: dict[str, list[ClientProtocolLiteral]] | None = None
    expires_at: str | None = None
    traffic_limit_gb: float | None = Field(default=None, ge=0, le=100000)
    max_devices: int | None = Field(default=None, ge=0, le=50)
    payment_note: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_client_name(v)

    @field_validator("expires_at")
    @classmethod
    def _check_expires_at(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return ""
        try:
            datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Некорректный формат даты expires_at (ожидается ISO 8601)") from exc
        return cleaned


class ClientRenewRequest(BaseModel):
    add_days: int | None = Field(default=None, ge=1, le=3650)
    set_unlimited_time: bool = False
    traffic_limit_gb: float | None = Field(default=None, ge=0, le=100000)
    reset_traffic: bool = False
    enable_client: bool = False
    payment_note: str = Field(default="", max_length=300)


class ClientPublicRead(BaseModel):
    id: str
    name: str
    tg_id: str | None
    use_warp: bool = False
    enabled_protocols: list[ClientProtocolLiteral] = Field(
        default_factory=lambda: list(ALL_CLIENT_PROTOCOLS)
    )
    multi_server_enabled: bool = True
    server_protocols: dict[str, list[ClientProtocolLiteral]] = Field(default_factory=dict)
    max_devices: int = 0
    enabled: bool
    status: ClientStatusLiteral
    expires_at: str | None
    days_left: int | None
    traffic_limit_bytes: int
    traffic_up_bytes: int
    traffic_down_bytes: int
    traffic_total_bytes: int
    traffic_percent: float | None
    traffic_reset_epoch: int = 0
    last_seen_at: str | None
    online: bool
    payment_note: str
    notes: str
    created_at: str
    updated_at: str
    sync: dict[str, Any] | None = None


class ClientRead(ClientPublicRead):
    sub_token: str
    vless_uuid: str
    hysteria2_password: str


class RenewalLogRead(BaseModel):
    id: str
    client_id: str
    delta_days: int | None
    new_expires_at: str | None
    traffic_limit_bytes: int
    payment_note: str
    created_at: str


class BackupRead(BaseModel):
    id: str
    server_id: str
    ssh_alias: str = ""
    archive_path: str
    filename: str
    size_bytes: int
    content_sha256: str = ""
    catalog_version: int = 1
    verified_at: str | None = None
    verify_error: str = ""
    created_at: str


CascadeTransportLiteral = Literal["vless_reality", "amneziawg"]
CascadeRoutingModeLiteral = Literal["all_except_ru", "only_selected_via_cascade", "all_via_cascade"]


class CascadeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    entry_server_id: str = Field(..., min_length=1)
    exit_server_id: str = Field(..., min_length=1)
    backup_exit_server_id: str | None = None
    transport: CascadeTransportLiteral = "vless_reality"
    mtu: int = Field(default=1280, ge=576, le=1500)
    failover_enabled: bool = True
    failover_timeout_sec: int = Field(default=15, ge=5, le=120)
    routing_mode: CascadeRoutingModeLiteral = "all_except_ru"
    routing_categories: list[str] = Field(
        default_factory=lambda: ["ru-blocked", "youtube", "meta", "discord", "ai"]
    )
    custom_cascade_domains: list[str] = Field(default_factory=list)
    custom_direct_domains: list[str] = Field(default_factory=list)
    service_routes: dict[str, str] = Field(default_factory=dict)
    publish_in_subscription: bool = False
    subscription_label: str = Field(default="", max_length=80)
    entry_failover_enabled: bool = True
    enabled: bool = True


class CascadeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    entry_server_id: str | None = None
    exit_server_id: str | None = None
    backup_exit_server_id: str | None = None
    transport: CascadeTransportLiteral | None = None
    mtu: int | None = Field(default=None, ge=576, le=1500)
    failover_enabled: bool | None = None
    failover_timeout_sec: int | None = Field(default=None, ge=5, le=120)
    routing_mode: CascadeRoutingModeLiteral | None = None
    routing_categories: list[str] | None = None
    custom_cascade_domains: list[str] | None = None
    custom_direct_domains: list[str] | None = None
    service_routes: dict[str, str] | None = None
    publish_in_subscription: bool | None = None
    subscription_label: str | None = Field(default=None, max_length=80)
    entry_failover_enabled: bool | None = None
    enabled: bool | None = None


class CascadeRead(BaseModel):
    id: str
    name: str
    entry_server_id: str
    exit_server_id: str
    backup_exit_server_id: str | None
    entry_server_name: str = ""
    exit_server_name: str = ""
    backup_exit_server_name: str = ""
    transport: CascadeTransportLiteral
    mtu: int
    failover_enabled: bool
    failover_timeout_sec: int
    routing_mode: CascadeRoutingModeLiteral
    routing_categories: list[str]
    custom_cascade_domains: list[str]
    custom_direct_domains: list[str]
    service_routes: dict[str, str] = Field(default_factory=dict)
    publish_in_subscription: bool = False
    subscription_label: str = ""
    entry_failover_enabled: bool = True
    entry_failover_active: bool = False
    enabled: bool
    status: Literal["draft", "ready", "active"]
    created_at: str
    updated_at: str


RoutingModeLiteral = Literal["only_selected_via_vpn", "all_except_direct"]


class RoutingProfileUpdate(BaseModel):
    mode: RoutingModeLiteral = "only_selected_via_vpn"
    categories: list[str] = Field(
        default_factory=lambda: ["ru-blocked", "youtube", "meta", "discord", "ai"]
    )
    custom_vpn_domains: list[str] = Field(default_factory=list)
    custom_direct_domains: list[str] = Field(default_factory=list)


class RoutingProfileRead(RoutingProfileUpdate):
    id: str = "default"
    updated_at: str = ""


class SubscriptionRequest(BaseModel):
    client_name: str = Field(..., min_length=1, max_length=64)
    server_host: str = Field(..., min_length=1, max_length=255)
    server_label: str = ""
    sub_url: str | None = None
    vless_uuid: str | None = None
    vless_port: int = Field(default=443, ge=1, le=65535)
    reality_public_key: str | None = None
    reality_short_id: str = ""
    reality_sni: str = "www.microsoft.com"
    xhttp_sni: str = "www.apple.com"
    reality_fp: str = "firefox"
    vless_transport: Literal["tcp", "xhttp", "grpc"] = "xhttp"
    vless_path: str = "/xhttp"
    xhttp_padding_bytes: str = "100-1000"
    xhttp_mode: str = "auto"
    include_vision_fallback: bool = True
    enabled_protocols: list[ClientProtocolLiteral] = Field(
        default_factory=lambda: list(ALL_CLIENT_PROTOCOLS)
    )
    self_steal_active: bool = False
    hysteria2_password: str | None = None
    hysteria2_port: int = Field(default=443, ge=1, le=65535)
    hysteria2_port_hopping: str = ""
    hysteria2_sni: str | None = None
    hysteria2_obfs_enabled: bool = True
    hysteria2_obfs_password: str | None = None
    hysteria2_insecure: bool = False
    hysteria2_pin_sha256: str = ""
    https_proxy_enabled: bool = False
    https_proxy_port: int = Field(default=18443, ge=1, le=65535)
    traffic_up_bytes: int = 0
    traffic_down_bytes: int = 0
    traffic_limit_bytes: int = 0
    expires_unix: int = 0


class SubscriptionBundle(BaseModel):
    client_name: str
    sub_url: str | None = None
    included_servers: list[str] = Field(default_factory=list)
    pending_publication: list[str] = Field(default_factory=list)
    uris: list[str]
    vless_uri: str | None = None
    vless_vision_uri: str | None = None
    hysteria2_uri: str | None = None
    https_proxy_uri: str | None = None
    subscription_base64: str
    subscription_userinfo_header: str
    xkeen_04_outbounds_json: str = ""
    xkeen_05_routing_json: str = ""
    mihomo_yaml: str = ""
    happ_routing_deeplink: str = ""
    happ_import_hint: str
    hiddify_import_hint: str


_KEENETIC_TARGET_RE = re.compile(r"^[A-Za-z0-9._@-]{1,128}$")
_KEENETIC_DIR_RE = re.compile(r"^/[A-Za-z0-9/_.-]{1,200}$")
KeeneticRestartCmd = Literal["xkeen -restart", "/opt/etc/init.d/S99xkeen restart", "none"]


class KeeneticProfile(BaseModel):
    ssh_target: str = Field(default="root@192.168.1.1", min_length=1, max_length=128)
    port: int = Field(default=222, ge=1, le=65535)
    configs_dir: str = Field(default="/opt/etc/xray/configs", min_length=2, max_length=200)
    restart_command: KeeneticRestartCmd = "xkeen -restart"
    auto_backup: bool = True

    @field_validator("ssh_target")
    @classmethod
    def _validate_target(cls, v: str) -> str:
        clean = v.strip()
        if not clean or clean.startswith("-") or not _KEENETIC_TARGET_RE.match(clean):
            raise ValueError("Некорректный SSH-адрес роутера (допустимы alias или user@host)")
        return clean

    @field_validator("configs_dir")
    @classmethod
    def _validate_dir(cls, v: str) -> str:
        clean = v.strip().rstrip("/") or "/"
        if ".." in clean or not _KEENETIC_DIR_RE.match(clean):
            raise ValueError("Некорректный путь к каталогу конфигов XKeen")
        return clean


RouterCore = Literal["xray", "mihomo", "none"]


class KeeneticTestResult(BaseModel):
    reachable: bool
    ssh_target: str
    port: int
    configs_dir_exists: bool = False
    xkeen_installed: bool = False
    active_core: RouterCore = "none"
    opt_disk: str = ""
    error: str | None = None


class KeeneticPushRequest(BaseModel):
    client_id: str | None = None
    server_id: str | None = None
    push_outbounds: bool = True
    push_routing: bool = True


class KeeneticPushResult(BaseModel):
    ok: bool
    pushed_files: list[str] = Field(default_factory=list)
    backup_dir: str | None = None
    restart_output: str = ""
    error: str | None = None
