from __future__ import annotations

import asyncio
import base64
import copy
import logging
import os
import secrets
import shutil
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.bot_api import BotConfigUpdate, BotRuntimeManager, create_bot_router
from app.config import Settings, get_settings, installed_version
from app.fleet import FleetHealthCache, FleetHealthReport, collect_fleet_health, invalidate_security_cache
from app.geoip import country_code_to_flag, lookup_host_geoip, prepend_country_flag
from app.jobs import InstallJobManager, InstallJobStatus
from app.monitor import (
    client_cascade_protocols,
    poll_server_stats,
    run_stats_poll_loop,
    server_sync_lock,
    sync_clients_locked,
    sync_clients_to_server,
)
from app.watchdog import (
    WatchdogService,
    WatchdogSettingsPublic,
    WatchdogSettingsUpdate,
)
from app.db import (
    BackupRead,
    BackupRepository,
    RemoteCleanupRepository,
    CascadeCreate,
    CascadeRead,
    CascadeRepository,
    CascadeUpdate,
    ClientAlreadyExistsError,
    ClientCreate,
    ClientPublicRead,
    ClientRead,
    ClientRenewRequest,
    ClientRepository,
    ClientUpdate,
    Database,
    KeeneticProfile,
    KeeneticPushRequest,
    KeeneticPushResult,
    KeeneticTestResult,
    RenewalLogRead,
    RoutingProfileRead,
    RoutingProfileUpdate,
    RoutingRepository,
    ServerAlreadyExistsError,
    ClientSyncStage,
    ServerCreate,
    ServerRead,
    ServerRepository,
    ServerUpdate,
    SettingsRepository,
    SubscriptionBundle,
    SubscriptionRequest,
    TunnelStatus,
)
from app.db.models import ALL_CLIENT_PROTOCOLS
from app.proxy import AgentProxyClient, AgentProxyError
from app.routing import (
    LiveExitSpec,
    RoutingCategory,
    build_live_cascade_payload,
    list_routing_categories,
    render_cascade_entry_config,
    render_happ_routing,
    render_xkeen_05_routing,
)
from app.ssh.safety import ForbiddenTargetError, assert_ld_operation_allowed, assert_target_allowed
from app.ssh import (
    BootstrapReport,
    BootstrapStep,
    PreflightReport,
    SSHHostEntry,
    SSHTunnelManager,
    ServerSecurityStatus,
    change_ssh_port_via_ssh,
    check_vps_security_via_ssh,
    configure_ufw_via_ssh,
    enable_bbr_via_ssh,
    fetch_agent_token_via_ssh,
    harden_vps_via_ssh,
    install_vps_agent_via_ssh,
    list_ssh_aliases,
    push_xkeen_configs,
    run_ssh_preflight,
    sync_ufw_port_via_ssh,
    test_keenetic_connection,
)
from app.ssh.bootstrap import cleanup_vps_via_ssh, disable_bbr_via_ssh
from app.ssh.keenetic import validate_keenetic_target
from app.ssh.tunnel import LOCAL_AGENT_ALIAS
from app.subscriptions import (
    build_multi_server_subscription_bundle,
    build_subscription_bundle,
)

logger = logging.getLogger("vpspanel.main")

STACK_CACHE_PREFIX = "stack_cache:"


def _stack_cache_projection(stack: dict[str, Any]) -> dict[str, Any]:
    """Keep only the stack fields that subscription links are built from.

    The cached copy lets subscriptions be rebuilt while a node is offline. It must not become a
    second copy of the node's secrets (REALITY private key, Hysteria2 and WireGuard server keys), so
    everything _build_subscription_request does not read is dropped.
    """
    sources: dict[str, tuple[dict[str, Any], tuple[str, ...]]] = {
        "gateway": (
            stack.get("gateway"),
            ("domain", "self_steal_active"),
        ),
        "xray": (
            stack.get("xray"),
            (
                "reality_public_key",
                "reality_short_id",
                "reality_sni",
                "xhttp_sni",
                "transport",
                "path",
                "xhttp_padding_bytes",
                "xhttp_mode",
                "utls_fingerprint",
                "enable_https_proxy",
                "https_proxy_port",
            ),
        ),
        "hysteria2": (
            stack.get("hysteria2"),
            (
                "listen_port",
                "port_hopping",
                "port_hopping_active",
                "sni",
                "mode",
                "salamander_password",
                "insecure",
                "pin_sha256",
            ),
        ),
    }
    projection: dict[str, Any] = {}
    for section, (raw, fields) in sources.items():
        if isinstance(raw, dict):
            projection[section] = {name: raw[name] for name in fields if name in raw}
    return projection


def _iso_to_unix(value: str | None) -> int:
    if not value:
        return 0
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return 0


class IssueServerTlsRequest(BaseModel):
    domain: str = Field(..., min_length=3, max_length=255)
    email: str = Field(default="", max_length=255)


class ApplySniRequest(BaseModel):
    reality_sni: str = Field(..., min_length=3, max_length=255)


class ScanSniRequest(BaseModel):
    extra_domains: list[str] = Field(default_factory=list)


class ToggleServiceRequest(BaseModel):
    enabled: bool


class ChangeSshPortRequest(BaseModel):
    new_port: int = Field(..., ge=1024, le=65535)
    keep_old_port: bool = True


class DoctorFixRequest(BaseModel):
    fix_action: str = Field(..., min_length=1, max_length=64)


class BootstrapServerRequest(BaseModel):
    install_agent: bool = True
    enable_bbr: bool = True
    configure_ufw: bool = False
    auto_connect: bool = True
    auto_deploy_stack: bool = True
    sync_clients: bool = True
    issue_tls_domain: str = Field(default="", max_length=255)
    tls_email: str = Field(default="", max_length=255)


class StealthTuningRequest(BaseModel):
    utls_fingerprint: Literal["chrome", "safari", "firefox"] | None = None
    rotate_xhttp_path: bool = False
    awg2_mimicry: bool | None = None
    awg_protocol_version: Literal["3.1", "1.5"] | None = None
    hysteria2_port_hopping: str | None = None
    block_bittorrent: bool | None = None
    block_ru_traffic: bool | None = None


class DecoyApplyRequest(BaseModel):
    template: str = "random"
    custom_html: str = Field(default="", max_length=250_000)


class WatchdogTestAlertRequest(BaseModel):
    channel: str = Field(default="macos")


class CascadeFailoverRequest(BaseModel):
    active: bool


class BulkAccessRequest(BaseModel):
    target_type: Literal["server", "cascade"]
    target_id: str = Field(..., min_length=1, max_length=64)
    action: Literal["enable", "disable"]
    scope: Literal["all", "selected"] = "all"
    client_ids: list[str] = Field(default_factory=list)


class DeleteServerRequest(BaseModel):
    mode: Literal["panel_only", "clean_stack", "clean_vps"] = "panel_only"
    delete_backups: bool = False


UnifiedDecoyTemplate = Literal[
    "random",
    "cloud-platform",
    "design-studio",
    "logistics-hub",
    "dev-journal",
    "status-page",
    "custom",
]


class UnifiedDecoyPayload(BaseModel):
    """Decoy site settings for the unified subscription domain.

    mode: none  -> no decoy on the unified domain
          clone -> repeat the decoy of source_server_id (snapshot taken at save time)
          new   -> explicit template (or custom HTML), same options as on a server
    """

    mode: Literal["none", "clone", "new"] = "none"
    source_server_id: str = Field(default="", max_length=64)
    template: UnifiedDecoyTemplate = "random"
    custom_html: str = Field(default="", max_length=250_000)


class SubscriptionSettingsPayload(BaseModel):
    unified_domain: str = Field(default="", max_length=255)
    decoy: UnifiedDecoyPayload | None = None
    # None keeps the address already stored. An empty string clears it.
    tls_email: str | None = Field(default=None, max_length=255)
    # Ask every connected node for a Let's Encrypt cert of the unified domain.
    # Off by default so a domain-only save does not start Certbot.
    issue_certificate: bool = False
    # Optional list of server IDs included in multi-server subscriptions (None keeps saved / all).
    multi_server_ids: list[str] | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    from app.ssh.safety import configure_protected_hosts

    panel_credentials: bytes | None = None
    if cfg.panel_password_file is not None:
        try:
            panel_password = cfg.panel_password_file.read_text(encoding="ascii").strip()
            if len(panel_password) == 64 and all(char in "0123456789abcdef" for char in panel_password):
                panel_credentials = base64.b64encode(f"gutpanel:{panel_password}".encode("ascii"))
        except (OSError, UnicodeError):
            pass
        if panel_credentials is None:
            raise RuntimeError("Файл пароля панели недоступен или имеет неверный формат.")

    hosts_path = cfg.protected_hosts_path or (cfg.db_path.parent / "protected-hosts.json")
    configure_protected_hosts(hosts_path, required=cfg.require_protected_hosts)
    db = Database(cfg.db_path)
    repo = ServerRepository(db)
    clients_repo = ClientRepository(db)
    routing_repo = RoutingRepository(db)
    backups_repo = BackupRepository(db)
    cleanups_repo = RemoteCleanupRepository(db)
    cascades_repo = CascadeRepository(db)
    settings_repo = SettingsRepository(db)
    backups_root = cfg.db_path.parent / "backups"
    local_agent_socket = cfg.local_agent_data_dir / "agent.sock" if cfg.local_agent_data_dir else None
    tunnels = SSHTunnelManager(
        port_start=cfg.tunnel_port_start,
        port_end=cfg.tunnel_port_end,
        state_file=cfg.db_path.parent / "tunnels.json",
        local_agent_socket=local_agent_socket,
        local_agent_port=cfg.local_agent_port,
    )
    proxy = AgentProxyClient(
        timeout=cfg.agent_timeout_seconds,
        local_agent_socket=local_agent_socket,
        local_agent_port=cfg.local_agent_port,
    )
    jobs = InstallJobManager()
    bg_tasks: set[asyncio.Task[Any]] = set()

    def _ld_refusal(srv: ServerRead, operation: str, requested_name: str = "") -> str | None:
        try:
            assert_ld_operation_allowed(
                operation,
                ssh_alias=srv.ssh_alias,
                host=srv.host,
                domain=srv.domain,
                ssh_config_path=cfg.ssh_config_path,
                requested_name=requested_name,
            )
        except ForbiddenTargetError as exc:
            return str(exc)
        return None

    def _guard_ld(srv: ServerRead, operation: str, requested_name: str = "") -> None:
        reason = _ld_refusal(srv, operation, requested_name)
        if reason:
            raise HTTPException(status_code=409, detail=reason)

    async def _sync_single_server(
        srv: ServerRead,
        *,
        restart_services: bool = True,
        only_client_ids: set[str] | None = None,
        stack_cache: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        local_port = tunnels.get_local_port(srv.id)
        if local_port is None:
            clients_repo.mark_server_sync_error(srv.id, "SSH-туннель не подключён")
            return {
                "ok": False,
                "offline": True,
                "server_id": srv.id,
                "server_name": srv.name,
                "error": "SSH-туннель не подключён",
            }
        outcome = await sync_clients_to_server(
            srv.id,
            local_port=local_port,
            clients_repo=clients_repo,
            proxy=proxy,
            restart_services=restart_services,
        )
        applied = bool(outcome["confirmed"])
        err_msg = str(outcome.get("error") or "")
        if outcome.get("status_code") and not applied and not outcome.get("raw"):
            return {
                "ok": False,
                "offline": False,
                "server_id": srv.id,
                "server_name": srv.name,
                "status_code": outcome.get("status_code"),
                "error": err_msg,
            }
        # The node saved the configs when the snapshot was accepted, so subscriptions are republished
        # either way: a restart that is still pending only delays when the new credentials go live.
        published = 0
        if outcome.get("raw"):
            published = await _publish_all_subscriptions(
                srv.id,
                stack_cache=stack_cache,
                only_client_ids=only_client_ids,
            )
            if applied and only_client_ids is None:
                with suppress(Exception):
                    await _apply_saved_unified_decoy_to_server(srv)
        raw = outcome.get("raw") if isinstance(outcome.get("raw"), dict) else {}
        return {
            "ok": applied,
            "saved": bool(raw) and not outcome.get("stale"),
            "applied": applied,
            "offline": False,
            "server_id": srv.id,
            "server_name": srv.name,
            "synced": raw.get("synced", 0),
            "active": raw.get("active", 0),
            "failed_services": outcome.get("failed_services") or [],
            "published_subscriptions": published,
            "warnings": outcome.get("warnings") or [],
            "error": err_msg,
            "raw": raw,
            "status_code": outcome.get("status_code"),
        }

    async def _connect_server_tunnel(
        srv: ServerRead,
        *,
        sync_if_needed: bool = True,
    ) -> TunnelStatus:
        st = await tunnels.connect(srv.id, srv.ssh_alias, srv.agent_port)
        if st.state == "connected" and st.local_port is not None:
            same_host = srv.ssh_alias == LOCAL_AGENT_ALIAS
            token = None
            if not same_host:
                token = await fetch_agent_token_via_ssh(srv.ssh_alias)
                proxy.set_port_token(st.local_port, token)
            if st.agent_healthy:
                auth_ok, auth_err = await proxy.verify_auth(st.local_port)
                if not auth_ok:
                    st.agent_healthy = False
                    if same_host:
                        st.last_error = auth_err or "Не удалось авторизоваться у локального vps-agent."
                    elif token is None:
                        st.last_error = (
                            f"{auth_err or 'Ошибка авторизации vps-agent (401)'} — "
                            f"не удалось прочитать /opt/vpspanel/data/.agent_token по SSH "
                            f"(проверьте права root или sudo -n для алиаса {srv.ssh_alias})"
                        )
                    else:
                        st.last_error = auth_err or "Ошибка авторизации vps-agent (401)"
                elif sync_if_needed and clients_repo.needs_server_sync(srv.id):
                    await _sync_single_server(srv, restart_services=True)
            await _flush_remote_cleanups(srv.id)
        return st

    async def _disconnect_server_tunnel(
        server_id: str,
        *,
        manual: bool = True,
    ) -> TunnelStatus:
        prev_port = tunnels.get_local_port(server_id)
        st = await tunnels.disconnect(server_id, manual=manual)
        proxy.clear_port_token(prev_port)
        clients_repo.clear_server_online(server_id)
        return st

    fleet_cache = FleetHealthCache()
    watchdog = WatchdogService(
        servers_repo=repo,
        settings_repo=settings_repo,
        tunnels=tunnels,
        proxy=proxy,
        connect_server_fn=_connect_server_tunnel,
        disconnect_server_fn=lambda sid: _disconnect_server_tunnel(sid, manual=False),
        cascades_repo=cascades_repo,
        on_cascade_failover_change=lambda: _republish_all_connected_subscriptions(),
    )
    bot_manager = BotRuntimeManager(
        settings=cfg,
        settings_repo=settings_repo,
        servers_repo=repo,
    )

    def _tidy_stack_caches() -> tuple[int, int]:
        """Drop caches of removed servers and strip what is left to the projection."""
        known_ids = {s.id for s in repo.list_servers()}
        removed = 0
        trimmed = 0
        for key in settings_repo.list_json_keys(STACK_CACHE_PREFIX):
            value = settings_repo.get_json(key)
            if key[len(STACK_CACHE_PREFIX) :] not in known_ids or not isinstance(value, dict):
                settings_repo.delete_json(key)
                removed += 1
            else:
                projection = _stack_cache_projection(value)
                if projection != value:
                    settings_repo.set_json(key, projection)
                    trimmed += 1
        return removed, trimmed

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        tunnels.cleanup_orphaned_tunnels()
        removed_caches, trimmed_caches = _tidy_stack_caches()
        if removed_caches or trimmed_caches:
            logger.info(
                "Очистка кэша конфигураций узлов: удалено %d, сокращено %d",
                removed_caches,
                trimmed_caches,
            )
        poll_task: asyncio.Task[None] | None = None
        fleet_cache_task: asyncio.Task[None] | None = None
        watchdog_task: asyncio.Task[None] | None = None
        bot_supervisor_task: asyncio.Task[None] | None = None
        if cfg.stats_poll_interval_seconds > 0:
            poll_task = asyncio.create_task(
                run_stats_poll_loop(
                    cfg.stats_poll_interval_seconds,
                    repo,
                    clients_repo,
                    tunnels,
                    proxy,
                    on_tick=_flush_remote_cleanups,
                )
            )
            fleet_cache_task = asyncio.create_task(
                fleet_cache.run_loop(
                    repo,
                    tunnels,
                    proxy,
                    watchdog=watchdog,
                    interval_seconds=15.0,
                )
            )
        if cfg.enable_watchdog:
            watchdog_task = asyncio.create_task(watchdog.run_loop())
        bot_supervisor_task = asyncio.create_task(bot_manager.run_supervisor_loop())
        try:
            yield
        finally:
            for task in (poll_task, fleet_cache_task, watchdog_task, bot_supervisor_task):
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            bot_manager.shutdown_sync()
            await tunnels.close_all()

    app = FastAPI(
        title="GutPanel Mac Control Plane",
        version=installed_version(),
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.repo = repo
    app.state.clients_repo = clients_repo
    app.state.routing_repo = routing_repo
    app.state.tunnels = tunnels
    app.state.proxy = proxy
    app.state.watchdog = watchdog
    app.state.fleet_cache = fleet_cache
    app.state.jobs = jobs
    bg_tasks: set[asyncio.Task[Any]] = set()

    def _spawn_bg_task(coro: Any) -> asyncio.Task[Any]:
        t = asyncio.create_task(coro)
        bg_tasks.add(t)
        t.add_done_callback(bg_tasks.discard)
        return t

    @app.exception_handler(ForbiddenTargetError)
    async def forbidden_target_handler(_request: Request, exc: ForbiddenTargetError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    allowed_origins = set(cfg.cors_origins) | {
        f"http://{cfg.host}:{cfg.port}",
        f"http://127.0.0.1:{cfg.port}",
        f"http://localhost:{cfg.port}",
    }
    allowed_hosts = {cfg.host, "127.0.0.1", "localhost"}

    @app.middleware("http")
    async def local_csrf_and_host_guard(request: Request, call_next: Any) -> Any:
        host_header = (request.headers.get("host") or "").split(":", 1)[0].strip().lower()
        if not host_header or host_header not in allowed_hosts:
            return JSONResponse(
                status_code=403,
                content={"detail": "Недопустимый заголовок Host"},
            )
        path = request.url.path
        is_bot_api = path.startswith("/api/bot/v1/")
        is_health = request.method == "GET" and path == "/api/health"
        if panel_credentials is not None and not is_health and not is_bot_api:
            scheme, _, supplied = (request.headers.get("authorization") or "").partition(" ")
            if scheme.lower() != "basic" or not secrets.compare_digest(
                supplied.strip().encode("utf-8"), panel_credentials
            ):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Требуется вход в GutPanel"},
                    headers={"WWW-Authenticate": 'Basic realm="GutPanel"'},
                )
        if (
            request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and path.startswith("/api/")
            and not is_bot_api
        ):
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch_site and sec_fetch_site not in {"same-origin", "same-site", "none"}:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Запрос отклонён защитой от CSRF (cross-site)"},
                )
            origin = (request.headers.get("origin") or "").strip()
            if origin and origin not in allowed_origins:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Недопустимый Origin (CSRF protection)"},
                )
            referer = (request.headers.get("referer") or "").strip()
            if not origin and referer:
                if not any(referer.startswith(o + "/") or referer == o for o in allowed_origins):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Недопустимый Referer (CSRF protection)"},
                    )
        return await call_next(request)

    async def _get_server_tunnel_state(server_id: str) -> str:
        st = await tunnels.get_status(server_id, check_health=False)
        return st.state

    app.include_router(
        create_bot_router(
            cfg,
            clients_repo,
            repo,
            settings_repo,
            on_clients_changed=lambda restart: _sync_connected_servers(restart_services=restart),
            get_server_state=_get_server_tunnel_state,
        )
    )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "vpspanel-mac-backend",
            "version": installed_version(),
            "bind": f"{cfg.host}:{cfg.port}",
        }

    @app.get("/api/ssh/aliases", response_model=list[SSHHostEntry])
    async def get_ssh_aliases() -> list[SSHHostEntry]:
        return list_ssh_aliases(cfg.ssh_config_path)

    @app.get("/api/fleet/health", response_model=FleetHealthReport)
    async def get_fleet_health(
        force_security: bool = Query(default=False),
        fresh: bool = Query(default=False),
    ) -> FleetHealthReport:
        return await fleet_cache.get_or_refresh(
            repo=repo,
            tunnels=tunnels,
            proxy=proxy,
            watchdog=watchdog,
            fresh=fresh,
            force_security=force_security,
        )

    @app.get("/api/fleet/stream")
    async def stream_fleet_health(request: Request) -> StreamingResponse:
        async def _events():
            q = fleet_cache.subscribe()
            try:
                latest = fleet_cache.get_latest()
                if latest is not None:
                    yield f"event: fleet\ndata: {latest.model_dump_json()}\n\n"
                else:
                    fleet_cache.trigger_background_refresh(
                        repo, tunnels, proxy, watchdog=watchdog
                    )
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        report = await asyncio.wait_for(q.get(), timeout=20.0)
                        yield f"event: fleet\ndata: {report.model_dump_json()}\n\n"
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            except asyncio.CancelledError:
                raise
            finally:
                fleet_cache.unsubscribe(q)

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/watchdog/status")
    async def get_watchdog_status() -> dict[str, Any]:
        return watchdog.get_status()

    @app.put("/api/watchdog/settings", response_model=WatchdogSettingsPublic)
    async def update_watchdog_settings(
        payload: WatchdogSettingsUpdate,
    ) -> WatchdogSettingsPublic:
        return watchdog.save_settings(payload)

    @app.post("/api/watchdog/test-alert")
    async def test_watchdog_alert(payload: WatchdogTestAlertRequest) -> dict[str, Any]:
        ch = payload.channel if payload.channel in {"macos", "telegram", "all"} else "macos"
        return await watchdog.send_test_alert(ch)  # type: ignore[arg-type]

    @app.post("/api/servers/connect-all")
    async def connect_all_servers() -> dict[str, Any]:
        servers = repo.list_servers()

        async def _connect_one(srv: ServerRead) -> dict[str, Any]:
            st = await _connect_server_tunnel(srv)
            ssh_connected = st.state == "connected"
            agent_ready = ssh_connected and bool(st.agent_healthy)
            clients_applied = agent_ready and not clients_repo.needs_server_sync(srv.id)
            return {
                "server_id": srv.id,
                "name": srv.name,
                "state": st.state,
                "ssh_connected": ssh_connected,
                "agent_ready": agent_ready,
                "clients_applied": clients_applied,
                "local_port": st.local_port,
                "error": st.last_error,
            }

        results = await asyncio.gather(*[_connect_one(s) for s in servers])
        ssh_connected_count = sum(1 for r in results if r["ssh_connected"])
        agent_ready_count = sum(1 for r in results if r["agent_ready"])
        applied_count = sum(1 for r in results if r["clients_applied"])
        return {
            "ok": agent_ready_count == len(servers),
            "connected": ssh_connected_count,
            "ssh_connected": ssh_connected_count,
            "agent_ready": agent_ready_count,
            "clients_applied": applied_count,
            "total": len(servers),
            "results": list(results),
        }

    # --- Servers ---

    def _with_client_sync(srv: ServerRead) -> ServerRead:
        state = clients_repo.get_server_sync_state(srv.id)
        return srv.model_copy(
            update={
                "client_sync": ClientSyncStage(
                    needs_sync=clients_repo.needs_server_sync(srv.id),
                    last_synced_at=state["last_synced_at"] if state else None,
                    last_error=state["last_error"] if state else "",
                )
            }
        )

    @app.get("/api/servers", response_model=list[ServerRead])
    async def list_servers() -> list[ServerRead]:
        servers = repo.list_servers()
        result: list[ServerRead] = []
        for srv in servers:
            srv.tunnel = await tunnels.get_status(srv.id, check_health=False)
            result.append(_with_client_sync(srv))
        return result

    @app.get("/api/geoip")
    async def geoip_lookup(host: str = Query(..., min_length=1, max_length=255)) -> dict[str, str]:
        return await lookup_host_geoip(host)

    @app.post("/api/servers", response_model=ServerRead, status_code=201)
    async def create_server(payload: ServerCreate) -> ServerRead:
        assert_target_allowed(
            ssh_alias=payload.ssh_alias,
            host=payload.host,
            domain=payload.domain,
            ssh_config_path=cfg.ssh_config_path,
        )
        cc = payload.country_code.strip().upper()
        flag = payload.country_flag.strip()
        if cc and not flag:
            flag = country_code_to_flag(cc)
        if not cc and (payload.host.strip() or payload.domain.strip()):
            geo = await lookup_host_geoip(payload.host.strip() or payload.domain.strip())
            cc = geo.get("country_code", "")
            flag = geo.get("flag", "")
        if flag:
            payload = payload.model_copy(
                update={
                    "name": prepend_country_flag(payload.name, flag),
                    "country_code": cc,
                    "country_flag": flag,
                }
            )
        try:
            srv = repo.create_server(payload)
        except ServerAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        srv.tunnel = await tunnels.get_status(srv.id, check_health=False)
        return srv

    @app.get("/api/servers/{server_id}", response_model=ServerRead)
    async def get_server(server_id: str) -> ServerRead:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        srv.tunnel = await tunnels.get_status(srv.id, check_health=True)
        return _with_client_sync(srv)

    @app.patch("/api/servers/{server_id}", response_model=ServerRead)
    async def update_server(server_id: str, payload: ServerUpdate) -> ServerRead:
        before = repo.get_server(server_id)
        if not before:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        assert_target_allowed(
            ssh_alias=payload.ssh_alias if payload.ssh_alias is not None else before.ssh_alias,
            host=payload.host if payload.host is not None else before.host,
            domain=payload.domain if payload.domain is not None else before.domain,
            ssh_config_path=cfg.ssh_config_path,
        )
        try:
            srv = repo.update_server(server_id, payload)
        except ServerAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")

        was_connected = tunnels.get_local_port(server_id) is not None
        if was_connected and (
            srv.ssh_alias != before.ssh_alias or srv.agent_port != before.agent_port
        ):
            await _disconnect_server_tunnel(server_id)
            srv.tunnel = await _connect_server_tunnel(srv)
        else:
            srv.tunnel = await tunnels.get_status(srv.id, check_health=False)

        if tunnels.get_local_port(server_id) is not None and (
            srv.host != before.host or srv.domain != before.domain
        ):
            await _publish_all_subscriptions(server_id)
        return srv

    async def _prefetch_stack_cache(servers: list[ServerRead]) -> dict[str, dict[str, Any]]:
        """Fetch api/stack/config concurrently once per connected server to share across republishes."""
        cache: dict[str, dict[str, Any]] = {}

        async def _fetch_one(s: ServerRead) -> None:
            lp = tunnels.get_local_port(s.id)
            if lp is None:
                return
            try:
                stack = await proxy.request(lp, "GET", "api/stack/config")
                if isinstance(stack, dict):
                    proj = _stack_cache_projection(stack)
                    settings_repo.set_json(f"{STACK_CACHE_PREFIX}{s.id}", proj)
                    cache[s.id] = proj
            except AgentProxyError:
                pass

        await asyncio.gather(*(_fetch_one(s) for s in servers), return_exceptions=True)
        return cache

    async def _republish_all_connected_subscriptions(
        *,
        only_client_ids: set[str] | None = None,
    ) -> tuple[int, int]:
        """Republish subscriptions concurrently on every currently connected VPS."""
        connected = [
            other
            for other in repo.list_servers()
            if tunnels.get_local_port(other.id) is not None
        ]
        if not connected:
            return 0, 0
        shared_cache = await _prefetch_stack_cache(connected)

        async def _pub_one(other: ServerRead) -> tuple[bool, int]:
            try:
                cnt = await _publish_all_subscriptions(
                    other.id,
                    stack_cache=shared_cache,
                    only_client_ids=only_client_ids,
                )
                return True, cnt
            except Exception:
                return False, 0

        results = await asyncio.gather(*(_pub_one(other) for other in connected))
        servers_updated = sum(1 for ok, _ in results if ok)
        subs_published = sum(cnt for ok, cnt in results if ok)
        return servers_updated, subs_published

    def _delete_server_local_state(
        server_id: str,
        *,
        delete_backups: bool = False,
    ) -> tuple[bool, int, list[str]]:
        backup_files = [Path(b.archive_path) for b in backups_repo.list_backups(server_id)]
        deleted = repo.delete_server(server_id)
        if not deleted:
            return False, 0, []
        removed_backups = 0
        backup_errors: list[str] = []
        if delete_backups:
            for bf in backup_files:
                try:
                    if bf.is_file():
                        bf.unlink()
                        removed_backups += 1
                except OSError as exc:
                    backup_errors.append(f"{bf.name}: {exc}")
            server_backup_dir = backups_root / server_id
            if server_backup_dir.is_dir():
                try:
                    shutil.rmtree(server_backup_dir)
                except OSError as exc:
                    backup_errors.append(f"{server_backup_dir.name}: {exc}")
            if not backup_errors:
                backups_repo.delete_for_server(server_id)
        invalidate_security_cache(server_id)
        settings_repo.delete_json(f"{STACK_CACHE_PREFIX}{server_id}")
        return True, removed_backups, backup_errors

    @app.get("/api/servers/{server_id}/cascade-dependencies")
    async def list_server_cascade_dependencies(server_id: str) -> list[dict[str, str]]:
        if not repo.get_server(server_id):
            raise HTTPException(status_code=404, detail="Сервер не найден")
        found: list[dict[str, str]] = []
        for cascade in cascades_repo.list_cascades():
            role = _cascade_role(cascade, server_id)
            if role is None:
                continue
            found.append(
                {
                    "cascade_id": cascade.id,
                    "name": cascade.name,
                    "role": role,
                    "status": cascade.status,
                }
            )
        return found

    @app.delete("/api/servers/{server_id}")
    async def delete_server(
        server_id: str,
        delete_backups: bool = Query(default=False),
    ) -> dict[str, Any]:
        if not repo.get_server(server_id):
            raise HTTPException(status_code=404, detail="Сервер не найден")
        settled = await _settle_cascades_for_removed_server(server_id)
        await _disconnect_server_tunnel(server_id)
        deleted, removed_backups, backup_errors = _delete_server_local_state(
            server_id,
            delete_backups=delete_backups,
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        await _republish_all_connected_subscriptions()
        return {
            "deleted": True,
            "backups_deleted": delete_backups and not backup_errors,
            "removed_backups": removed_backups,
            "backup_errors": backup_errors,
            "cascade_dependencies": settled["dependencies"],
            "queued_cleanups": settled["queued"],
            "cascade_warnings": settled["warnings"],
        }

    @app.post("/api/servers/{server_id}/delete/start", response_model=InstallJobStatus)
    async def start_delete_server_job(
        server_id: str,
        payload: DeleteServerRequest | None = None,
    ) -> InstallJobStatus:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        req = payload or DeleteServerRequest()
        mode = req.mode
        if mode in {"clean_stack", "clean_vps"}:
            _guard_ld(srv, mode)

        planned_steps: list[tuple[str, str]] = []
        if mode == "clean_stack":
            planned_steps.append(("vps_cleanup", "Очистка VPN-стека на VPS"))
        elif mode == "clean_vps":
            planned_steps.append(("vps_cleanup", "Полная очистка GutPanel на VPS"))
        planned_steps.extend(
            [
                ("disconnect", "Закрытие SSH-туннеля"),
                ("local_cleanup", "Удаление сервера и бэкапов на Mac" if req.delete_backups else "Удаление сервера из панели (бэкапы сохраняются)"),
                ("republish_subs", "Обновление подписок на оставшихся VPS"),
            ]
        )

        job = jobs.create_job(
            server_id=srv.id,
            server_name=srv.name,
            ssh_alias=srv.ssh_alias,
            planned_steps=planned_steps,
            start_log=f"Запуск удаления сервера {srv.name} ({srv.ssh_alias}), режим: {mode}",
        )

        async def _runner() -> None:
            try:
                if mode in {"clean_stack", "clean_vps"}:
                    jobs.mark_step_running(
                        job.job_id,
                        "vps_cleanup",
                        "Подключаюсь по SSH для очистки контейнеров...",
                    )
                    try:
                        msg = await cleanup_vps_via_ssh(srv.ssh_alias, mode=mode)
                        jobs.mark_step_done(job.job_id, "vps_cleanup", "ok", msg)
                    except Exception as exc:
                        jobs.mark_step_done(job.job_id, "vps_cleanup", "fail", str(exc))
                        jobs.finish_job(job.job_id, ok=False, error=str(exc))
                        return

                settled = await _settle_cascades_for_removed_server(srv.id)
                if settled["warnings"]:
                    jobs.append_log(job.job_id, "; ".join(settled["warnings"]))
                jobs.mark_step_running(job.job_id, "disconnect", "Закрываю SSH-туннель...")
                await _disconnect_server_tunnel(srv.id)
                jobs.mark_step_done(job.job_id, "disconnect", "ok", "SSH-туннель закрыт")

                jobs.mark_step_running(
                    job.job_id,
                    "local_cleanup",
                    "Удаляю сервер и локальные архивы бэкапов..."
                    if req.delete_backups
                    else "Удаляю карточку сервера (локальные бэкапы сохраняются)...",
                )
                _, removed_backups, backup_errors = _delete_server_local_state(
                    srv.id,
                    delete_backups=req.delete_backups,
                )
                if backup_errors:
                    local_msg = f"Карточка удалена, но часть архивов не удалось удалить: {'; '.join(backup_errors)}"
                    local_status = "warn"
                elif req.delete_backups:
                    local_msg = f"Сервер и локальные бэкапы ({removed_backups}) удалены из панели"
                    local_status = "ok"
                else:
                    local_msg = "Сервер удалён из панели, локальные архивы бэкапов сохранены на диске"
                    local_status = "ok"
                jobs.mark_step_done(
                    job.job_id,
                    "local_cleanup",
                    local_status,
                    local_msg,
                )

                jobs.mark_step_running(
                    job.job_id,
                    "republish_subs",
                    "Переопубликовываю подписки на оставшихся подключённых VPS...",
                )
                srv_upd, subs_upd = await _republish_all_connected_subscriptions()
                jobs.mark_step_done(
                    job.job_id,
                    "republish_subs",
                    "ok",
                    f"Обновлено серверов: {srv_upd}, подписок: {subs_upd}"
                    if srv_upd > 0
                    else "Нет других подключённых VPS (обновится при подключении)",
                )
                jobs.finish_job(
                    job.job_id,
                    ok=True,
                    done_log="Удаление сервера завершено",
                )
            except Exception as exc:
                jobs.finish_job(job.job_id, ok=False, error=str(exc))

        _spawn_bg_task(_runner())
        return job

    @app.post("/api/servers/{server_id}/connect", response_model=TunnelStatus)
    async def connect_server(server_id: str) -> TunnelStatus:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return await _connect_server_tunnel(srv)

    @app.post("/api/servers/{server_id}/disconnect", response_model=TunnelStatus)
    async def disconnect_server(server_id: str) -> TunnelStatus:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return await _disconnect_server_tunnel(srv.id)

    @app.get("/api/servers/{server_id}/tunnel", response_model=TunnelStatus)
    async def get_tunnel_status(server_id: str) -> TunnelStatus:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return await tunnels.get_status(srv.id, check_health=True)

    @app.post("/api/servers/{server_id}/preflight", response_model=PreflightReport)
    async def preflight_server(server_id: str) -> PreflightReport:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return await run_ssh_preflight(srv.ssh_alias)

    async def _execute_bootstrap(
        srv: ServerRead,
        payload: BootstrapServerRequest,
        job_id: str | None = None,
    ) -> BootstrapReport:
        server_id = srv.id
        steps: list[BootstrapStep] = []
        agent_src = Path(__file__).resolve().parent.parent.parent / "vps-agent"

        def _start(step_id: str, msg: str = "") -> None:
            if job_id:
                jobs.mark_step_running(job_id, step_id, msg)

        def _record(
            step_id: str,
            title: str,
            status: Literal["ok", "fail", "skipped"],
            detail: str,
        ) -> None:
            steps.append(BootstrapStep(id=step_id, title=title, status=status, detail=detail))
            if job_id:
                jobs.mark_step_done(job_id, step_id, status, detail, title=title)

        # 1. Read-only SSH Preflight
        _start("preflight", f"Проверка SSH-подключения к {srv.ssh_alias}...")
        pf = await run_ssh_preflight(srv.ssh_alias)
        if not pf.reachable:
            err = pf.error or "Сервер недоступен по SSH"
            _record("preflight", "SSH Preflight", "fail", err)
            return BootstrapReport(ok=False, steps=steps, error=err)
        _record(
            "preflight",
            "SSH Preflight",
            "ok",
            f"{pf.os_pretty} · {pf.virtualization} · диск {pf.disk_root}",
        )

        # 2. Install/update Docker + vps-agent on 127.0.0.1:7777
        if payload.install_agent:
            _start("install_agent", "Загрузка исходников и сборка Docker-образа vps-agent...")
            try:
                install_msg = await install_vps_agent_via_ssh(srv.ssh_alias, agent_src)
                _record("install_agent", "Установка Docker и vps-agent", "ok", install_msg)
            except Exception as exc:
                _record("install_agent", "Установка Docker и vps-agent", "fail", str(exc))
                return BootstrapReport(ok=False, steps=steps, error=str(exc))
        else:
            _record(
                "install_agent",
                "Установка Docker и vps-agent",
                "skipped",
                "Пропущено по настройкам мастера",
            )

        # 3. Enable TCP BBR
        if payload.enable_bbr:
            bbr_refusal = _ld_refusal(srv, "bbr")
            if bbr_refusal:
                _record("bbr", "Ускорение TCP BBR", "fail", bbr_refusal)
            else:
                _start("bbr", "Включение TCP BBR и fq...")
                try:
                    bbr_res = await enable_bbr_via_ssh(srv.ssh_alias)
                    _record(
                        "bbr",
                        "Ускорение TCP BBR",
                        "ok",
                        f"{bbr_res.get('current')} ({bbr_res.get('default_qdisc')})",
                    )
                except Exception as exc:
                    _record("bbr", "Ускорение TCP BBR", "fail", str(exc))
        else:
            _record("bbr", "Ускорение TCP BBR", "skipped", "Отключено")

        # 4. Open SSH tunnel to 127.0.0.1:7777
        local_port = tunnels.get_local_port(srv.id)
        if payload.auto_connect:
            _start("tunnel", f"Открытие SSH-туннеля к 127.0.0.1:{srv.agent_port} и загрузка токена...")
            st = await _connect_server_tunnel(srv)
            if st.state != "connected" or st.local_port is None or not st.agent_healthy:
                err_msg = st.last_error or "Не удалось поднять SSH-туннель к vps-agent"
                _record("tunnel", "SSH-туннель к агенту", "fail", err_msg)
                return BootstrapReport(ok=False, steps=steps, error=err_msg)
            local_port = st.local_port
            _record(
                "tunnel",
                "SSH-туннель к агенту",
                "ok",
                f"127.0.0.1:{local_port} → 127.0.0.1:{srv.agent_port}",
            )
        else:
            _record("tunnel", "SSH-туннель к агенту", "skipped", "Не выбрано")

        # 5. Optional safe UFW + SSH hardening (after tunnel so UFW opens actual random UDP ports & hopping range)
        if payload.configure_ufw:
            ufw_refusal = _ld_refusal(srv, "ufw")
            if ufw_refusal:
                _record("ufw", "Hardening (SSH без пароля + UFW + fail2ban)", "fail", ufw_refusal)
            else:
                _start("ufw", "Настройка SSH без пароля, UFW и fail2ban...")
                try:
                    udp_ports, udp_ranges = await _resolve_server_ufw_udp_rules(
                        srv.id, local_port=local_port, require_open_tunnel=True
                    )
                    hard_res = await harden_vps_via_ssh(
                        srv.ssh_alias,
                        udp_ports=udp_ports,
                        udp_ranges=udp_ranges,
                    )
                    _record(
                        "ufw",
                        "Hardening (SSH без пароля + UFW + fail2ban)",
                        "ok" if hard_res.get("ok") else "fail",
                        str(hard_res.get("message", "UFW и SSH усилены")),
                    )
                except Exception as exc:
                    _record("ufw", "Hardening (SSH без пароля + UFW + fail2ban)", "fail", str(exc))
        else:
            _record("ufw", "Настройка UFW", "skipped", "Не выбрано")

        # 6. Sync clients + Deploy VPN stack (Gateway + Xray + Hysteria2 + AmneziaWG)
        deploy_refusal = _ld_refusal(srv, "deploy") if payload.auto_deploy_stack else None
        if deploy_refusal:
            _record(
                "deploy_stack",
                "Развёртывание VPN-стека и сайта-заглушки",
                "fail",
                deploy_refusal,
            )
        elif payload.auto_deploy_stack and local_port is not None:
            _start("deploy_stack", "Синхронизация клиентов и запуск контейнеров VPN-стека...")
            try:
                if payload.sync_clients:
                    async with server_sync_lock(server_id):
                        outcome = await sync_clients_locked(
                            server_id,
                            local_port=local_port,
                            clients_repo=clients_repo,
                            proxy=proxy,
                            restart_services=False,
                            mark_on_confirm=False,
                        )
                        if not outcome["confirmed"]:
                            raise AgentProxyError(
                                int(outcome.get("status_code") or 502),
                                str(outcome.get("error") or "Клиенты не применены"),
                            )
                        dep = await proxy.request(
                            local_port=local_port,
                            method="POST",
                            path="api/stack/deploy",
                            timeout_override=240.0,
                        )
                        clients_repo.mark_server_synced(
                            server_id,
                            outcome["desired_fp"],
                            outcome["desired_active_ids"],
                            revision=outcome["revision"],
                        )
                else:
                    dep = await proxy.request(
                        local_port=local_port,
                        method="POST",
                        path="api/stack/deploy",
                        timeout_override=240.0,
                    )
                _record(
                    "deploy_stack",
                    "Развёртывание VPN-стека и сайта-заглушки",
                    "ok",
                    dep.get("message", "Стек запущен"),
                )
            except AgentProxyError as exc:
                _record("deploy_stack", "Развёртывание VPN-стека и сайта-заглушки", "fail", exc.detail)
                return BootstrapReport(ok=False, steps=steps, error=exc.detail)
        else:
            _record(
                "deploy_stack",
                "Развёртывание VPN-стека",
                "skipped",
                "Не выбрано или туннель не открыт",
            )

        # 7. Optional Let's Encrypt TLS certificate
        clean_domain = (payload.issue_tls_domain or "").strip().lower().rstrip(".")
        tls_refusal = _ld_refusal(srv, "tls", requested_name=clean_domain) if clean_domain else None
        if tls_refusal:
            _record(
                "tls",
                f"Выпуск Let's Encrypt TLS ({clean_domain})",
                "fail",
                tls_refusal,
            )
        elif clean_domain and local_port is not None:
            _start("tls", f"Запрос Let's Encrypt сертификата для {clean_domain}...")
            try:
                tls_res = await proxy.request(
                    local_port=local_port,
                    method="POST",
                    path="api/tls/issue",
                    json_body={"domain": clean_domain, "email": payload.tls_email.strip()},
                    timeout_override=240.0,
                )
                repo.update_server(server_id, ServerUpdate(domain=clean_domain))
                _record(
                    "tls",
                    f"Выпуск Let's Encrypt TLS ({clean_domain})",
                    "ok",
                    tls_res.get("message", "Сертификат выпущен"),
                )
            except AgentProxyError as exc:
                _record("tls", f"Выпуск Let's Encrypt TLS ({clean_domain})", "fail", exc.detail)
        else:
            _record(
                "tls",
                "Выпуск Let's Encrypt TLS",
                "skipped",
                "Домен не указан (можно выпустить позже на Dashboard)",
            )

        # 8. Publish multi-server subscriptions
        if payload.sync_clients and local_port is not None:
            _start("subscriptions", "Публикация подписок (/sub/<token>) на узле...")
            pub_count = await _publish_all_subscriptions(server_id)
            _record(
                "subscriptions",
                "Публикация подписок (/sub/<token>)",
                "ok",
                f"Опубликовано подписок: {pub_count}",
            )
        else:
            _record(
                "subscriptions",
                "Публикация подписок (/sub/<token>)",
                "skipped",
                "Пропущено",
            )

        has_fail = any(s.status == "fail" for s in steps)
        return BootstrapReport(
            ok=not has_fail,
            steps=steps,
            error="Один из опциональных шагов завершился с ошибкой" if has_fail else None,
        )

    @app.post("/api/servers/{server_id}/bootstrap", response_model=BootstrapReport)
    async def bootstrap_server(
        server_id: str, payload: BootstrapServerRequest
    ) -> BootstrapReport:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return await _execute_bootstrap(srv, payload, job_id=None)

    @app.post(
        "/api/servers/{server_id}/bootstrap/start",
        response_model=InstallJobStatus,
        status_code=202,
    )
    async def start_bootstrap_job(
        server_id: str, payload: BootstrapServerRequest
    ) -> InstallJobStatus:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")

        clean_domain = (payload.issue_tls_domain or "").strip().lower().rstrip(".")
        planned_steps: list[tuple[str, str]] = [
            ("preflight", "SSH Preflight"),
            ("install_agent", "Установка Docker и vps-agent"),
            ("bbr", "Ускорение TCP BBR"),
            ("ufw", "Hardening (SSH без пароля + UFW + fail2ban)" if payload.configure_ufw else "Настройка UFW"),
            ("tunnel", "SSH-туннель к агенту"),
            ("deploy_stack", "Развёртывание VPN-стека и сайта-заглушки"),
            ("tls", f"Выпуск Let's Encrypt TLS ({clean_domain})" if clean_domain else "Выпуск Let's Encrypt TLS"),
            ("subscriptions", "Публикация подписок (/sub/<token>)"),
        ]
        job = jobs.create_job(
            server_id=srv.id,
            server_name=srv.name,
            ssh_alias=srv.ssh_alias,
            planned_steps=planned_steps,
        )

        async def _runner() -> None:
            try:
                report = await _execute_bootstrap(srv, payload, job_id=job.job_id)
                jobs.finish_job(job.job_id, ok=report.ok, error=report.error)
            except Exception as exc:
                jobs.finish_job(job.job_id, ok=False, error=str(exc))

        task = asyncio.create_task(_runner())
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)
        return job

    @app.get("/api/jobs", response_model=list[InstallJobStatus])
    async def list_install_jobs() -> list[InstallJobStatus]:
        return jobs.list_jobs()

    @app.get("/api/jobs/{job_id}", response_model=InstallJobStatus)
    async def get_install_job(job_id: str) -> InstallJobStatus:
        job = jobs.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Задача установки не найдена")
        return job

    _AGENT_PROXY_READS = {"health", "system/metrics", "services", "doctor"}
    _AGENT_PROXY_SERVICES = {"gateway", "xray", "hysteria2", "amneziawg", "warp", "adguard"}
    _AGENT_PROXY_ACTIONS = {"start", "stop", "restart", "apply"}

    def _agent_proxy_allowed(method: str, agent_path: str, body: Any) -> bool:
        path = agent_path.strip("/")
        if not path or ".." in path.split("/"):
            return False
        if method == "GET" and path in _AGENT_PROXY_READS:
            return True
        parts = path.split("/")
        return (
            method == "POST"
            and parts[0] == "services"
            and len(parts) == 3
            and parts[1] in _AGENT_PROXY_SERVICES
            and parts[2] == "action"
            and isinstance(body, dict)
            and set(body) == {"action"}
            and body.get("action") in _AGENT_PROXY_ACTIONS
        )

    @app.api_route(
        "/api/servers/{server_id}/agent/{agent_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    async def proxy_to_agent(server_id: str, agent_path: str, request: Request) -> Any:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        body: Any = None
        if request.method in {"POST", "PUT", "PATCH"}:
            raw = await request.body()
            if raw:
                body = await request.json()
        agent_rel = agent_path.strip("/")
        if agent_rel.startswith("services/gateway/"):
            _guard_ld(srv, "gateway")
        elif request.method != "GET" and (
            agent_rel == "stack/deploy" or agent_rel.startswith("tls/")
        ):
            requested = str(body.get("domain") or "") if isinstance(body, dict) else ""
            _guard_ld(srv, "tls" if agent_rel.startswith("tls/") else "deploy", requested_name=requested)
        elif request.method != "GET" and agent_rel.startswith("decoy/"):
            _guard_ld(srv, "decoy")
        elif request.method != "GET" and agent_rel == "tools/stealth-tuning":
            _guard_ld(srv, "stealth")
        elif agent_rel.startswith("backup/restore"):
            _guard_ld(srv, "restore")
        if not _agent_proxy_allowed(request.method, agent_path, body):
            raise HTTPException(status_code=404, detail="Операция агента не входит в список панели")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(
                status_code=503,
                detail="SSH-туннель к серверу не открыт. Нажмите «Подключиться».",
            )

        try:
            return await proxy.request(
                local_port=local_port,
                method=request.method,
                path=f"api/{agent_path.lstrip('/')}",
                json_body=body,
                params=dict(request.query_params),
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    def _subscription_settings() -> dict[str, Any]:
        saved = settings_repo.get_json("subscription") or {}
        return saved if isinstance(saved, dict) else {}

    def _get_unified_subscription_domain() -> str:
        return str(_subscription_settings().get("unified_domain") or "").strip().lower().rstrip(".")

    def _get_multi_subscription_server_ids() -> list[str] | None:
        saved = _subscription_settings()
        if "multi_server_ids" not in saved or saved.get("multi_server_ids") is None:
            return None
        raw = saved.get("multi_server_ids")
        if not isinstance(raw, list):
            return None
        return list(dict.fromkeys(str(item).strip() for item in raw if str(item).strip()))

    def _get_unified_tls_email() -> str:
        return str(_subscription_settings().get("tls_email") or "").strip()

    def _get_unified_decoy_config() -> dict[str, Any]:
        saved = settings_repo.get_json("subscription") or {}
        raw = saved.get("decoy") if isinstance(saved.get("decoy"), dict) else {}
        mode = str(raw.get("mode") or "none")
        if mode not in {"none", "clone", "new"}:
            mode = "none"
        return {
            "mode": mode,
            "source_server_id": str(raw.get("source_server_id") or ""),
            "template": str(raw.get("template") or "random"),
            "custom_html": str(raw.get("custom_html") or ""),
        }

    def _public_unified_decoy(cfg: dict[str, Any]) -> dict[str, Any]:
        return {
            "mode": cfg["mode"],
            "source_server_id": cfg["source_server_id"],
            "template": cfg["template"],
            "has_custom_html": bool(str(cfg.get("custom_html") or "").strip()),
        }

    async def _snapshot_decoy_from_server(source_server_id: str) -> tuple[str, str]:
        """Read the effective decoy of a server -> (template, custom_html) to repeat it elsewhere."""
        src = repo.get_server(source_server_id)
        if not src:
            raise HTTPException(status_code=400, detail="Сервер-источник заглушки не найден")
        local_port = tunnels.get_local_port(src.id)
        if local_port is None:
            raise HTTPException(
                status_code=503,
                detail=f"Сервер «{src.name}» не подключён: подключите его, чтобы повторить его заглушку",
            )
        try:
            exported = await proxy.request(local_port, "GET", "api/decoy/export", timeout_override=15.0)
        except AgentProxyError as exc:
            if exc.status_code != 404:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
            # Older agent without /api/decoy/export: fall back to presets (no custom HTML available).
            try:
                presets = await proxy.request(local_port, "GET", "api/decoy/presets", timeout_override=15.0)
            except AgentProxyError as exc2:
                raise HTTPException(status_code=exc2.status_code, detail=exc2.detail) from exc2
            if presets.get("current_template") == "custom":
                raise HTTPException(
                    status_code=409,
                    detail=f"Агент на «{src.name}» устарел и не отдаёт свой HTML: обновите агент и повторите",
                ) from exc
            return str(presets.get("resolved_template") or "random"), ""
        if exported.get("is_custom") and str(exported.get("custom_html") or "").strip():
            return "custom", str(exported["custom_html"])
        return str(exported.get("resolved_template") or "random"), ""

    async def _apply_unified_decoy(
        domain: str,
        cfg: dict[str, Any],
        *,
        only_server: ServerRead | None = None,
    ) -> dict[str, Any]:
        """Push the unified-domain decoy to connected VPS (or clear it when domain/mode is empty)."""
        active = bool(domain) and cfg["mode"] != "none"
        payload = {
            "domain": domain if active else "",
            "template": cfg["template"] if active else "random",
            "custom_html": cfg["custom_html"] if (active and cfg["template"] == "custom") else "",
        }
        servers = [only_server] if only_server else repo.list_servers()
        applied: list[str] = []
        unchanged: list[str] = []
        failed: list[dict[str, str]] = []
        skipped_offline: list[str] = []
        for srv in servers:
            decoy_refusal = _ld_refusal(srv, "decoy")
            if decoy_refusal:
                failed.append({"server_id": srv.id, "server_name": srv.name, "error": decoy_refusal})
                continue
            local_port = tunnels.get_local_port(srv.id)
            if local_port is None:
                skipped_offline.append(srv.name)
                continue
            try:
                res = await proxy.request(
                    local_port,
                    "POST",
                    "api/decoy/unified",
                    json_body=payload,
                    timeout_override=30.0,
                )
                (applied if res.get("changed") else unchanged).append(srv.name)
            except AgentProxyError as exc:
                if exc.status_code == 404 and not active:
                    continue  # older agent without the feature: nothing to clear
                failed.append(
                    {"server_id": srv.id, "server_name": srv.name, "error": str(exc.detail)}
                )
        return {
            "active": active,
            "applied": applied,
            "unchanged": unchanged,
            "failed": failed,
            "skipped_offline": skipped_offline,
        }

    async def _issue_unified_certificate(domain: str, email: str) -> dict[str, Any]:
        """Ask each connected node for a cert of the unified domain. One failure does not hide the rest."""

        async def _one(srv: ServerRead) -> dict[str, Any]:
            tls_refusal = _ld_refusal(srv, "tls", requested_name=domain)
            if tls_refusal:
                return {
                    "kind": "failed",
                    "server_id": srv.id,
                    "server_name": srv.name,
                    "error": tls_refusal,
                }
            local_port = tunnels.get_local_port(srv.id)
            if local_port is None:
                return {"kind": "offline", "server_name": srv.name}
            try:
                res = await proxy.request(
                    local_port,
                    "POST",
                    "api/tls/unified",
                    json_body={"domain": domain, "email": email},
                    timeout_override=240.0,
                )
            except AgentProxyError as exc:
                if exc.status_code == 404:
                    error = "агент устарел и не выпускает сертификат единого домена: обновите агент"
                else:
                    error = str(exc.detail)
                return {
                    "kind": "failed",
                    "server_id": srv.id,
                    "server_name": srv.name,
                    "error": error,
                }
            except Exception as exc:
                logger.exception("Выпуск сертификата единого домена на %s", srv.name)
                return {
                    "kind": "failed",
                    "server_id": srv.id,
                    "server_name": srv.name,
                    "error": f"Внутренняя ошибка: {exc}",
                }
            return {
                "kind": "issued",
                "server_id": srv.id,
                "server_name": srv.name,
                "expires_in_days": res.get("expires_in_days") if isinstance(res, dict) else None,
                "already": bool(res.get("already")) if isinstance(res, dict) else False,
            }

        rows = await asyncio.gather(*(_one(srv) for srv in repo.list_servers()))
        return {
            "requested": True,
            "issued": [
                {
                    "server_id": row["server_id"],
                    "server_name": row["server_name"],
                    "expires_in_days": row["expires_in_days"],
                    "already": row["already"],
                }
                for row in rows
                if row["kind"] == "issued"
            ],
            "failed": [
                {
                    "server_id": row["server_id"],
                    "server_name": row["server_name"],
                    "error": row["error"],
                }
                for row in rows
                if row["kind"] == "failed"
            ],
            "skipped_offline": [row["server_name"] for row in rows if row["kind"] == "offline"],
        }

    _cert_status_cache: dict[str, Any] = {"ts": 0.0, "domain": "", "data": None}
    _CERT_STATUS_TTL_SECONDS = 300.0

    async def _unified_certificate_status(force: bool = False) -> list[dict[str, Any]]:
        domain = _get_unified_subscription_domain()
        now = time.monotonic()
        cached_data = _cert_status_cache.get("data")
        if (
            not force
            and cached_data is not None
            and _cert_status_cache.get("domain") == domain
            and (now - float(_cert_status_cache.get("ts") or 0.0)) < _CERT_STATUS_TTL_SECONDS
        ):
            return list(cached_data)

        async def _one(srv: ServerRead) -> dict[str, Any]:
            if not domain:
                return {"server_id": srv.id, "server_name": srv.name, "state": "missing", "expires_in_days": None}
            local_port = tunnels.get_local_port(srv.id)
            if local_port is None:
                return {"server_id": srv.id, "server_name": srv.name, "state": "offline", "expires_in_days": None}
            try:
                res = await proxy.request(local_port, "GET", "api/tls/unified", timeout_override=8.0)
            except AgentProxyError as exc:
                error = (
                    "агент устарел и не сообщает статус сертификата"
                    if exc.status_code == 404
                    else str(exc.detail)
                )
                return {
                    "server_id": srv.id,
                    "server_name": srv.name,
                    "state": "unknown",
                    "expires_in_days": None,
                    "error": error,
                }
            except Exception as exc:
                logger.exception("Статус сертификата единого домена на %s", srv.name)
                return {
                    "server_id": srv.id,
                    "server_name": srv.name,
                    "state": "unknown",
                    "expires_in_days": None,
                    "error": str(exc),
                }
            valid = bool(res.get("tls_valid")) if isinstance(res, dict) else False
            return {
                "server_id": srv.id,
                "server_name": srv.name,
                "state": "issued" if valid else "missing",
                "expires_in_days": res.get("expires_in_days") if isinstance(res, dict) else None,
            }

        rows = list(await asyncio.gather(*(_one(srv) for srv in repo.list_servers())))
        _cert_status_cache["ts"] = time.monotonic()
        _cert_status_cache["domain"] = domain
        _cert_status_cache["data"] = rows
        return rows

    @app.get("/api/settings/subscription")
    async def get_subscription_settings(
        fresh: bool = Query(default=False),
        include_certificates: bool = Query(default=True),
    ) -> dict[str, Any]:
        return {
            "unified_domain": _get_unified_subscription_domain(),
            "tls_email": _get_unified_tls_email(),
            "decoy": _public_unified_decoy(_get_unified_decoy_config()),
            "certificates": (
                await _unified_certificate_status(force=fresh)
                if include_certificates
                else []
            ),
            "multi_server_ids": _get_multi_subscription_server_ids(),
        }

    @app.put("/api/settings/subscription")
    async def update_subscription_settings(
        payload: SubscriptionSettingsPayload,
    ) -> dict[str, Any]:
        import re as _re

        raw = payload.unified_domain.strip().lower()
        for prefix in ("https://", "http://"):
            if raw.startswith(prefix):
                raw = raw[len(prefix):]
        raw = raw.split("/", 1)[0].rstrip(".")
        if raw and not _re.match(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?\Z", raw):
            raise HTTPException(
                status_code=400,
                detail="Некорректный единый домен подписок (пример: sub.example.com)",
            )
        if payload.tls_email is None:
            tls_email = _get_unified_tls_email()
        else:
            tls_email = payload.tls_email.strip()
        if tls_email and not _re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+\Z", tls_email):
            raise HTTPException(status_code=400, detail="Некорректная почта для Let's Encrypt")

        prev_domain = _get_unified_subscription_domain()
        stored_cfg = _get_unified_decoy_config()
        if payload.decoy is None:
            decoy_cfg = stored_cfg
            decoy_error = ""
        else:
            req = payload.decoy
            decoy_cfg = {
                "mode": req.mode,
                "source_server_id": req.source_server_id.strip() if req.mode == "clone" else "",
                "template": req.template,
                "custom_html": req.custom_html,
            }
            decoy_error = ""
            if req.mode == "clone":
                if not decoy_cfg["source_server_id"] or not repo.get_server(decoy_cfg["source_server_id"]):
                    raise HTTPException(status_code=400, detail="Выберите сервер, с которого повторить заглушку")
                if raw:
                    try:
                        snap_tpl, snap_html = await _snapshot_decoy_from_server(
                            decoy_cfg["source_server_id"]
                        )
                        decoy_cfg["template"], decoy_cfg["custom_html"] = snap_tpl, snap_html
                    except HTTPException as exc:
                        # Keep the domain saved; report that the decoy could not be copied yet.
                        decoy_error = str(exc.detail)
                        decoy_cfg = stored_cfg
            elif req.mode == "new":
                if req.template == "custom" and not req.custom_html.strip():
                    if stored_cfg["template"] == "custom" and stored_cfg["custom_html"].strip():
                        decoy_cfg["custom_html"] = stored_cfg["custom_html"]
                    else:
                        raise HTTPException(
                            status_code=400,
                            detail="Для шаблона «Свой HTML» вставьте код страницы или загрузите .html",
                        )
            else:
                decoy_cfg["template"] = "random"
                decoy_cfg["custom_html"] = ""

        if payload.multi_server_ids is None:
            multi_server_ids = _get_multi_subscription_server_ids()
        else:
            known_ids = {s.id for s in repo.list_servers()}
            multi_server_ids = list(
                dict.fromkeys(
                    str(sid).strip()
                    for sid in payload.multi_server_ids
                    if str(sid).strip() in known_ids
                )
            )

        settings_repo.set_json(
            "subscription",
            {
                "unified_domain": raw,
                "tls_email": tls_email,
                "decoy": decoy_cfg,
                "multi_server_ids": multi_server_ids,
            },
        )
        srv_upd, subs_upd = await _republish_all_connected_subscriptions()
        if payload.decoy is None and raw == prev_domain and not payload.issue_certificate:
            decoy_result: dict[str, Any] = {
                "applied": [],
                "unchanged": [],
                "failed": [],
                "skipped_offline": [],
            }
        else:
            decoy_result = await _apply_unified_decoy(raw, decoy_cfg)
        if decoy_error:
            decoy_result["error"] = decoy_error
        decoy_result["config"] = _public_unified_decoy(decoy_cfg)
        # The decoy is applied first: its port-80 server block is what Let's Encrypt checks.
        if raw and payload.issue_certificate:
            tls_result = await _issue_unified_certificate(raw, tls_email)
        else:
            tls_result = {
                "requested": False,
                "issued": [],
                "failed": [],
                "skipped_offline": [],
            }
        return {
            "unified_domain": raw,
            "tls_email": tls_email,
            "multi_server_ids": multi_server_ids,
            "republished_servers": srv_upd,
            "republished_subscriptions": subs_upd,
            "decoy": decoy_result,
            "tls": tls_result,
            "certificates": await _unified_certificate_status(),
        }

    async def _apply_saved_unified_decoy_to_server(srv: ServerRead) -> None:
        """Best-effort: keep the unified-domain decoy in sync on a server that just (re)connected."""
        domain = _get_unified_subscription_domain()
        cfg = _get_unified_decoy_config()
        if not domain or cfg["mode"] == "none":
            return
        res = await _apply_unified_decoy(domain, cfg, only_server=srv)
        if res["failed"]:
            logger.warning(
                "Unified decoy not applied on %s: %s", srv.name, res["failed"][0]["error"]
            )

    async def _build_subscription_request(
        client: ClientRead,
        srv: ServerRead | None,
        include_server_label: bool = False,
        enabled_protocols: list[str] | None = None,
        stack_cache: dict[str, dict[str, Any]] | None = None,
    ) -> SubscriptionRequest:
        server_host = (
            (srv.domain or srv.host or srv.ssh_alias) if srv else "test.example.org"
        )
        unified_domain = _get_unified_subscription_domain()
        sub_domain = unified_domain or (srv.domain if srv else "")
        sub_url = f"https://{sub_domain}/sub/{client.sub_token}" if sub_domain else None

        reality_pbk = "PENDING_AGENT_X25519_PUBLIC_KEY"
        reality_sid = "a1b2c3d4"
        reality_sni = "www.microsoft.com"
        xhttp_sni = "www.apple.com"
        vless_transport: Any = "xhttp"
        vless_path = "/xhttp"
        xhttp_padding_bytes = "100-1000"
        xhttp_mode = "auto"
        reality_fp = "firefox"
        hy2_port = 443
        hy2_port_hopping = ""
        hy2_sni = server_host
        hy2_obfs_enabled = True
        hy2_obfs = "PENDING_AGENT_SALAMANDER"
        hy2_insecure = not bool(srv and srv.domain)
        hy2_pin_sha256 = ""
        https_proxy_enabled = False
        https_proxy_port = 18443
        self_steal_active = False

        if srv:
            stack: dict[str, Any] | None = None
            local_port = tunnels.get_local_port(srv.id)
            if local_port is not None:
                try:
                    if stack_cache is not None and srv.id in stack_cache:
                        stack = stack_cache[srv.id]
                    else:
                        stack = await proxy.request(local_port, "GET", "api/stack/config")
                        if isinstance(stack, dict):
                            stack = _stack_cache_projection(stack)
                            settings_repo.set_json(f"{STACK_CACHE_PREFIX}{srv.id}", stack)
                            if stack_cache is not None:
                                stack_cache[srv.id] = stack
                except AgentProxyError:
                    stack = None
            if stack is None:
                cached = settings_repo.get_json(f"{STACK_CACHE_PREFIX}{srv.id}")
                if isinstance(cached, dict):
                    stack = cached
            if stack is not None:
                gw = stack.get("gateway", {})
                xr = stack.get("xray", {})
                hy2 = stack.get("hysteria2", {})
                self_steal_active = bool(gw.get("self_steal_active", False))
                reality_pbk = xr.get("reality_public_key") or reality_pbk
                reality_sid = xr.get("reality_short_id") or reality_sid
                reality_sni = (
                    (gw.get("domain") or xr.get("reality_sni"))
                    if self_steal_active
                    else (xr.get("reality_sni") or reality_sni)
                )
                xhttp_sni = (
                    (gw.get("domain") or xr.get("xhttp_sni"))
                    if self_steal_active
                    else (xr.get("xhttp_sni") or xhttp_sni)
                )
                vless_transport = xr.get("transport") or vless_transport
                vless_path = xr.get("path") or vless_path
                xhttp_padding_bytes = xr.get("xhttp_padding_bytes") or xhttp_padding_bytes
                xhttp_mode = xr.get("xhttp_mode") or xhttp_mode
                reality_fp = xr.get("utls_fingerprint") or reality_fp
                https_proxy_enabled = bool(xr.get("enable_https_proxy", False))
                https_proxy_port = int(xr.get("https_proxy_port") or 18443)
                hy2_port = int(hy2.get("listen_port") or hy2_port)
                hy2_port_hopping = (
                    (hy2.get("port_hopping") or "")
                    if hy2.get("port_hopping_active")
                    else ""
                )
                hy2_sni = hy2.get("sni") or hy2_sni
                hy2_mode = str(hy2.get("mode") or "salamander_hopping")
                hy2_obfs_enabled = hy2_mode == "salamander_hopping"
                hy2_obfs = (hy2.get("salamander_password") or hy2_obfs) if hy2_obfs_enabled else ""
                hy2_insecure = bool(hy2.get("insecure", hy2_insecure))
                hy2_pin_sha256 = str(hy2.get("pin_sha256") or "")

        server_label = ""
        if srv:
            if srv.country_flag and srv.country_code:
                server_label = f"{srv.country_flag} {srv.country_code}"
            elif srv.country_flag:
                server_label = f"{srv.country_flag} {srv.name}"
            else:
                server_label = srv.name

        return SubscriptionRequest(
            client_name=client.name,
            server_host=server_host,
            server_label=server_label,
            sub_url=sub_url,
            vless_uuid=client.vless_uuid,
            vless_port=443,
            reality_public_key=reality_pbk,
            reality_short_id=reality_sid,
            reality_sni=reality_sni,
            xhttp_sni=xhttp_sni,
            reality_fp=reality_fp,
            vless_transport=vless_transport,
            vless_path=vless_path,
            xhttp_padding_bytes=xhttp_padding_bytes,
            xhttp_mode=xhttp_mode,
            include_vision_fallback=True,
            enabled_protocols=list(enabled_protocols) if enabled_protocols is not None else list(client.enabled_protocols),
            self_steal_active=self_steal_active,
            hysteria2_password=client.hysteria2_password,
            hysteria2_port=hy2_port,
            hysteria2_port_hopping=hy2_port_hopping,
            hysteria2_sni=hy2_sni,
            hysteria2_obfs_enabled=hy2_obfs_enabled,
            hysteria2_obfs_password=hy2_obfs,
            hysteria2_insecure=hy2_insecure,
            hysteria2_pin_sha256=hy2_pin_sha256,
            https_proxy_enabled=https_proxy_enabled,
            https_proxy_port=https_proxy_port,
            traffic_up_bytes=client.traffic_up_bytes,
            traffic_down_bytes=client.traffic_down_bytes,
            traffic_limit_bytes=client.traffic_limit_bytes,
            expires_unix=_iso_to_unix(client.expires_at),
        )

    async def _build_export_for_client(
        client: ClientRead,
        srv: ServerRead | None,
        aggregate_all: bool = True,
        stack_cache: dict[str, dict[str, Any]] | None = None,
    ) -> SubscriptionBundle:
        routing_profile = routing_repo.get_profile()
        def _with_pending(bundle: SubscriptionBundle, nodes: list[ServerRead]) -> SubscriptionBundle:
            pending = [node.name for node in nodes if clients_repo.needs_server_sync(node.id)]
            return bundle.model_copy(update={"pending_publication": pending})

        effective_multi = bool(aggregate_all and client.multi_server_enabled)
        if not effective_multi or srv is None:
            single_protos = (
                client.server_protocols[srv.id]
                if (srv is not None and srv.id in client.server_protocols)
                else client.enabled_protocols
            )
            req = await _build_subscription_request(
                client,
                srv,
                include_server_label=False,
                enabled_protocols=single_protos,
                stack_cache=stack_cache,
            )
            return _with_pending(build_subscription_bundle(req, routing_profile), [srv] if srv else [])

        # Collect primary server + connected servers or servers with cached stack config (C-5)
        def _has_cached_stack(server_id: str) -> bool:
            cached = settings_repo.get_json(f"{STACK_CACHE_PREFIX}{server_id}")
            if not isinstance(cached, dict):
                return False
            xr = cached.get("xray") or {}
            return bool(str(xr.get("reality_public_key") or "").strip())

        extra_connected = [
            other
            for other in repo.list_servers()
            if other.id != srv.id
            and (tunnels.get_local_port(other.id) is not None or _has_cached_stack(other.id))
        ]
        ordered_servers = [srv, *extra_connected]
        allowed_multi_ids = _get_multi_subscription_server_ids()
        if allowed_multi_ids is not None:
            allowed_set = set(allowed_multi_ids)
            ordered_servers = [item for item in ordered_servers if item.id in allowed_set]

        if client.server_protocols:
            selected_pairs = [
                (item, client.server_protocols[item.id])
                for item in ordered_servers
                if item.id in client.server_protocols and len(client.server_protocols[item.id]) > 0
            ]
        else:
            selected_pairs = [(item, client.enabled_protocols) for item in ordered_servers]

        # Build isolated published cascade profiles (e.g. RU -> Finland / RU -> NL)
        all_servers_map = {s.id: s for s in repo.list_servers()}
        cascade_reqs: list[SubscriptionRequest] = []
        cascade_nodes: list[ServerRead] = []
        for cascade in cascades_repo.list_cascades():
            if not (cascade.enabled and cascade.status == "active" and cascade.publish_in_subscription):
                continue
            cascade_protos = client_cascade_protocols(client, cascade.id)
            if "vless_xhttp" not in cascade_protos:
                continue

            base_label = (cascade.subscription_label or "").strip() or (
                f"{cascade.exit_server_name or 'Каскад'} · Каскад"
            )
            in_failover = bool(cascade.entry_failover_active)
            if in_failover:
                target_srv = all_servers_map.get(cascade.exit_server_id)
                if (
                    target_srv is None
                    or (
                        tunnels.get_local_port(target_srv.id) is None
                        and not _has_cached_stack(target_srv.id)
                    )
                ) and cascade.backup_exit_server_id:
                    target_srv = all_servers_map.get(cascade.backup_exit_server_id)
                if target_srv is None or (
                    tunnels.get_local_port(target_srv.id) is None
                    and not _has_cached_stack(target_srv.id)
                ):
                    continue
                failover_protos = [
                    p for p in ("vless_xhttp", "vless_vision") if p in cascade_protos
                ] or ["vless_xhttp"]
                req_item = await _build_subscription_request(
                    client,
                    target_srv,
                    include_server_label=True,
                    enabled_protocols=failover_protos,
                    stack_cache=stack_cache,
                )
                cascade_reqs.append(
                    req_item.model_copy(
                        update={
                            "server_label": f"{base_label} · Резерв",
                        }
                    )
                )
                cascade_nodes.append(target_srv)
            else:
                entry_srv = all_servers_map.get(cascade.entry_server_id)
                if entry_srv is None or (
                    tunnels.get_local_port(entry_srv.id) is None
                    and not _has_cached_stack(entry_srv.id)
                ):
                    continue
                req_item = await _build_subscription_request(
                    client,
                    entry_srv,
                    include_server_label=True,
                    enabled_protocols=["vless_xhttp"],
                    stack_cache=stack_cache,
                )
                cascade_reqs.append(
                    req_item.model_copy(
                        update={
                            "server_label": base_label,
                            "vless_path": f"/xh-{cascade.id}",
                            "include_vision_fallback": False,
                        }
                    )
                )
                cascade_nodes.append(entry_srv)

        if not selected_pairs and not cascade_reqs:
            req = await _build_subscription_request(
                client,
                srv,
                include_server_label=False,
                enabled_protocols=[],
                stack_cache=stack_cache,
            )
            return _with_pending(build_subscription_bundle(req, routing_profile), [srv])

        multi = (len(selected_pairs) + len(cascade_reqs)) > 1
        reqs = [
            await _build_subscription_request(
                client,
                item,
                include_server_label=multi,
                enabled_protocols=protos,
                stack_cache=stack_cache,
            )
            for item, protos in selected_pairs
        ]
        reqs.extend(cascade_reqs)
        all_nodes = [item for item, _protos in selected_pairs] + cascade_nodes
        return _with_pending(
            build_multi_server_subscription_bundle(reqs, routing_profile),
            all_nodes,
        )

    async def _publish_all_subscriptions_detailed(
        server_id: str,
        *,
        stack_cache: dict[str, dict[str, Any]] | None = None,
        only_client_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        local_port = tunnels.get_local_port(server_id)
        if not srv or local_port is None:
            return {
                "expected": 0,
                "written": 0,
                "applied": 0,
                "nginx_reloaded": False,
                "errors": ["SSH-туннель не подключён"],
            }
        active_clients = [
            c
            for c in clients_repo.list_clients()
            if c.status == "active"
            and (only_client_ids is None or c.id in only_client_ids)
        ]
        expected = len(active_clients)
        if expected == 0:
            return {
                "expected": 0,
                "written": 0,
                "applied": 0,
                "nginx_reloaded": True,
                "errors": [],
            }

        shared_cache: dict[str, dict[str, Any]] = stack_cache if stack_cache is not None else {}
        bodies: list[tuple[str, dict[str, Any]]] = []
        for idx, client in enumerate(active_clients):
            bundle = await _build_export_for_client(client, srv, stack_cache=shared_cache)
            routing_b64 = ""
            if bundle.happ_routing_deeplink.startswith("happ://routing/onadd/"):
                routing_b64 = bundle.happ_routing_deeplink.split("happ://routing/onadd/", 1)[1]
            bodies.append(
                (
                    client.name,
                    {
                        "sub_token": client.sub_token,
                        "base64_payload": bundle.subscription_base64,
                        "userinfo_header": bundle.subscription_userinfo_header,
                        "profile_title": f"GutPanel · {client.name}",
                        "routing_b64": routing_b64,
                        "max_devices": client.max_devices,
                        "reload_nginx": idx == expected - 1,
                    },
                )
            )

        if expected > 1:
            try:
                batch_resp = await proxy.request(
                    local_port=local_port,
                    method="POST",
                    path="api/subscriptions/publish-batch",
                    json_body={
                        "items": [{**b, "reload_nginx": False} for _, b in bodies],
                        "reload_nginx": True,
                    },
                    timeout_override=30.0,
                )
                if isinstance(batch_resp, dict) and "written" in batch_resp:
                    written = int(batch_resp.get("written", 0))
                    reloaded = bool(batch_resp.get("reloaded", True))
                    errors = [str(e) for e in (batch_resp.get("errors") or [])]
                    if not reloaded:
                        err_txt = str(batch_resp.get("reload_error") or "NGINX reload failed")
                        errors.append(f"NGINX reload: {err_txt}")
                    applied = written if reloaded else 0
                    return {
                        "expected": expected,
                        "written": written,
                        "applied": applied,
                        "nginx_reloaded": reloaded,
                        "errors": errors,
                    }
            except AgentProxyError as exc:
                if exc.status_code not in {404, 405, 501}:
                    pass

        written = 0
        reloaded = False
        errors: list[str] = []
        last_published_body: dict[str, Any] | None = None

        if expected == 1:
            cname, body = bodies[0]
            try:
                resp = await proxy.request(
                    local_port=local_port,
                    method="POST",
                    path="api/subscriptions/publish",
                    json_body={**body, "reload_nginx": True},
                    timeout_override=15.0,
                )
                written = 1
                last_published_body = body
                reloaded = bool(resp.get("reloaded", True))
                if not reloaded:
                    err_txt = str(resp.get("reload_error") or "NGINX reload failed")
                    errors.append(f"NGINX reload: {err_txt}")
            except AgentProxyError as exc:
                errors.append(f"{cname}: HTTP {exc.status_code}")
        else:
            sem = asyncio.Semaphore(8)

            async def _send_no_reload(cname: str, body: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
                async with sem:
                    try:
                        await proxy.request(
                            local_port=local_port,
                            method="POST",
                            path="api/subscriptions/publish",
                            json_body={**body, "reload_nginx": False},
                            timeout_override=15.0,
                        )
                        return True, body, ""
                    except AgentProxyError as exc:
                        return False, body, f"{cname}: HTTP {exc.status_code}"

            head_results = await asyncio.gather(
                *(_send_no_reload(cname, body) for cname, body in bodies[:-1])
            )
            for ok, body, err in head_results:
                if ok:
                    written += 1
                    last_published_body = body
                elif err:
                    errors.append(err)

            last_name, last_body = bodies[-1]
            try:
                resp = await proxy.request(
                    local_port=local_port,
                    method="POST",
                    path="api/subscriptions/publish",
                    json_body={**last_body, "reload_nginx": True},
                    timeout_override=15.0,
                )
                written += 1
                last_published_body = last_body
                reloaded = bool(resp.get("reloaded", True))
                if not reloaded:
                    err_txt = str(resp.get("reload_error") or "NGINX reload failed")
                    errors.append(f"NGINX reload: {err_txt}")
            except AgentProxyError as exc:
                errors.append(f"{last_name}: HTTP {exc.status_code}")

        if written > 0 and not reloaded and last_published_body is not None:
            try:
                resp = await proxy.request(
                    local_port=local_port,
                    method="POST",
                    path="api/subscriptions/publish",
                    json_body={**last_published_body, "reload_nginx": True},
                    timeout_override=15.0,
                )
                reloaded = bool(resp.get("reloaded", True))
                if not reloaded:
                    err_txt = str(resp.get("reload_error") or "NGINX reload failed")
                    errors.append(f"NGINX reload retry: {err_txt}")
            except AgentProxyError as exc:
                errors.append(f"NGINX reload retry: HTTP {exc.status_code}")
        applied = written if reloaded else 0
        return {
            "expected": expected,
            "written": written,
            "applied": applied,
            "nginx_reloaded": reloaded,
            "errors": errors,
        }

    async def _publish_all_subscriptions(
        server_id: str,
        *,
        stack_cache: dict[str, dict[str, Any]] | None = None,
        only_client_ids: set[str] | None = None,
    ) -> int:
        res = await _publish_all_subscriptions_detailed(
            server_id,
            stack_cache=stack_cache,
            only_client_ids=only_client_ids,
        )
        return int(res["applied"])

    @app.post("/api/servers/{server_id}/tls/issue")
    async def issue_server_tls(server_id: str, payload: IssueServerTlsRequest) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        clean_domain = payload.domain.strip().lower().rstrip(".")
        _guard_ld(srv, "tls", requested_name=clean_domain)
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            res = await proxy.request(
                local_port=local_port,
                method="POST",
                path="api/tls/issue",
                json_body={"domain": clean_domain, "email": payload.email.strip()},
                timeout_override=240.0,
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        repo.update_server(server_id, ServerUpdate(domain=clean_domain))
        published = await _publish_all_subscriptions(server_id)
        return {**res, "published_subscriptions": published}

    @app.post("/api/servers/{server_id}/publish-subscriptions")
    async def publish_server_subscriptions(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        if tunnels.get_local_port(server_id) is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        count = await _publish_all_subscriptions(server_id)
        return {"published": count}

    @app.post("/api/servers/{server_id}/poll-stats")
    async def trigger_poll_stats(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        if tunnels.get_local_port(server_id) is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        result = await poll_server_stats(server_id, clients_repo, tunnels, proxy)
        await _flush_remote_cleanups(server_id)
        if result.get("polled"):
            await _publish_all_subscriptions(server_id)
        return result

    async def _sync_connected_servers(
        restart_services: bool = True,
        *,
        only_client_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        synced_servers: list[dict[str, Any]] = []
        skipped_offline: list[str] = []
        errors: list[dict[str, str]] = []
        warnings: list[dict[str, str]] = []

        servers = repo.list_servers()
        connected_servers = [s for s in servers if tunnels.get_local_port(s.id) is not None]
        shared_cache = await _prefetch_stack_cache(connected_servers) if connected_servers else {}

        async def _sync_one(srv: ServerRead) -> dict[str, Any]:
            # Nodes are applied concurrently: each one restarts its own services, and a sequential pass
            # waits for the sum of those restarts (an access grant from the bot was outliving the bot's
            # HTTP timeout that way). One node failing must not hide the results of the others.
            try:
                return await _sync_single_server(
                    srv,
                    restart_services=restart_services,
                    only_client_ids=only_client_ids,
                    stack_cache=shared_cache,
                )
            except Exception as exc:
                logger.exception("Синхронизация сервера %s завершилась ошибкой", srv.name)
                return {
                    "ok": False,
                    "offline": False,
                    "server_id": srv.id,
                    "server_name": srv.name,
                    "error": f"Внутренняя ошибка синхронизации: {exc}",
                }

        outcomes = await asyncio.gather(*(_sync_one(srv) for srv in servers))

        for srv, outcome in zip(servers, outcomes, strict=True):
            warnings.extend(
                {"server_id": srv.id, "server_name": srv.name, "warning": warning}
                for warning in outcome.get("warnings") or []
            )
            if outcome["ok"]:
                synced_servers.append(
                    {
                        "server_id": srv.id,
                        "server_name": srv.name,
                        "synced": outcome.get("synced", 0),
                        "active": outcome.get("active", 0),
                        "published_subscriptions": outcome.get("published_subscriptions", 0),
                    }
                )
            elif outcome.get("offline"):
                skipped_offline.append(srv.name)
            else:
                errors.append(
                    {
                        "server_id": srv.id,
                        "server_name": srv.name,
                        "error": str(outcome.get("error") or "Ошибка синхронизации"),
                    }
                )

        return {
            "ok": len(errors) == 0 and len(skipped_offline) == 0,
            "synced_count": len(synced_servers),
            "synced_servers": synced_servers,
            "skipped_offline": skipped_offline,
            "errors": errors,
            "warnings": warnings,
        }

    @app.post("/api/servers/sync-all")
    async def sync_all_connected_servers() -> dict[str, Any]:
        return await _sync_connected_servers(restart_services=True)

    @app.post("/api/servers/{server_id}/sync-clients")
    async def sync_server_clients(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        outcome = await _sync_single_server(srv, restart_services=True)
        if not outcome["ok"]:
            raise HTTPException(
                status_code=int(outcome.get("status_code") or 502),
                detail=str(outcome.get("error") or "Ошибка синхронизации"),
            )
        res = {
            **(outcome.get("raw") or {}),
            "published_subscriptions": outcome.get("published_subscriptions", 0),
        }
        # The panel reads missing containers out of agents of any version; their own text may be absent.
        if outcome.get("warnings"):
            res["warnings"] = outcome["warnings"]
        return res

    @app.post("/api/servers/{server_id}/deploy")
    async def deploy_server_stack(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "deploy")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")

        # One executor for this node: the catalog is marked applied only after the stack deploy returns.
        try:
            async with server_sync_lock(server_id):
                outcome = await sync_clients_locked(
                    server_id,
                    local_port=local_port,
                    clients_repo=clients_repo,
                    proxy=proxy,
                    restart_services=False,
                    mark_on_confirm=False,
                )
                if not outcome["confirmed"]:
                    raise AgentProxyError(
                        int(outcome.get("status_code") or 502),
                        str(outcome.get("error") or "Клиенты не применены"),
                    )
                try:
                    deployed = await proxy.request(
                        local_port=local_port,
                        method="POST",
                        path="api/stack/deploy",
                        timeout_override=240.0,
                    )
                except AgentProxyError as exc:
                    clients_repo.mark_server_sync_error(
                        server_id,
                        f"Стек не запущен, клиенты не отмечены применёнными: {exc.detail}",
                    )
                    raise
                clients_repo.mark_server_synced(
                    server_id,
                    outcome["desired_fp"],
                    outcome["desired_active_ids"],
                    revision=outcome["revision"],
                )
                return deployed
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    # --- Control Plane Clients (limits, expiration, manual renewals, monitoring) ---

    @app.get("/api/clients", response_model=list[ClientPublicRead])
    async def list_clients() -> list[ClientPublicRead]:
        return [
            ClientPublicRead.model_validate(c.model_dump(exclude={"sub_token", "vless_uuid", "hysteria2_password"}))
            for c in clients_repo.list_clients()
        ]

    @app.post("/api/clients", response_model=ClientRead, status_code=201)
    async def create_client(payload: ClientCreate) -> ClientRead:
        try:
            created = clients_repo.create_client(payload)
        except ClientAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        created.sync = await _sync_connected_servers(
            restart_services=True,
            only_client_ids={created.id},
        )
        return created

    @app.post("/api/clients/bulk-access")
    async def bulk_update_client_access(payload: BulkAccessRequest) -> dict[str, Any]:
        all_servers = repo.list_servers()
        all_server_ids = [s.id for s in all_servers]
        all_clients = clients_repo.list_clients()
        selected_id_set = (
            {c.id for c in all_clients}
            if payload.scope == "all"
            else {cid for cid in payload.client_ids}
        )
        if payload.scope == "selected" and not selected_id_set:
            raise HTTPException(status_code=400, detail="Выберите хотя бы одного клиента")

        before_sig = clients_repo.compute_runtime_config_signature()
        changed_ids: set[str] = set()
        updated_multi_ids: list[str] | None = _get_multi_subscription_server_ids()
        updated_cascade_dump: dict[str, Any] | None = None

        if payload.target_type == "server":
            srv = repo.get_server(payload.target_id)
            if not srv:
                raise HTTPException(status_code=404, detail="Сервер не найден")

            prev_multi = _get_multi_subscription_server_ids()
            was_in_global = prev_multi is None or srv.id in prev_multi

            if payload.action == "enable":
                if prev_multi is not None and srv.id not in prev_multi:
                    next_multi = [*prev_multi, srv.id]
                    saved_sub = settings_repo.get_json("subscription") or {}
                    saved_sub["multi_server_ids"] = next_multi
                    settings_repo.set_json("subscription", saved_sub)
                    updated_multi_ids = next_multi
                for c in all_clients:
                    is_selected = c.id in selected_id_set
                    base_protos = list(c.enabled_protocols) or list(ALL_CLIENT_PROTOCOLS)
                    srv_map = {k: list(v) for k, v in (c.server_protocols or {}).items()}
                    if is_selected:
                        if srv_map:
                            if not srv_map.get(srv.id):
                                srv_map[srv.id] = base_protos
                                clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                                changed_ids.add(c.id)
                            elif not was_in_global:
                                changed_ids.add(c.id)
                        elif not was_in_global:
                            changed_ids.add(c.id)
                    elif payload.scope == "selected" and not was_in_global:
                        if not srv_map:
                            for sid in all_server_ids:
                                srv_map[sid] = [] if sid == srv.id else base_protos
                        else:
                            srv_map[srv.id] = []
                        clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
            else:
                if payload.scope == "all":
                    base_multi = list(prev_multi) if prev_multi is not None else list(all_server_ids)
                    next_multi = [sid for sid in base_multi if sid != srv.id]
                    saved_sub = settings_repo.get_json("subscription") or {}
                    saved_sub["multi_server_ids"] = next_multi
                    settings_repo.set_json("subscription", saved_sub)
                    updated_multi_ids = next_multi
                    for c in all_clients:
                        srv_map = {k: list(v) for k, v in (c.server_protocols or {}).items()}
                        if srv_map and srv_map.get(srv.id):
                            srv_map[srv.id] = []
                            clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                        changed_ids.add(c.id)
                else:
                    for c in all_clients:
                        if c.id not in selected_id_set:
                            continue
                        base_protos = list(c.enabled_protocols) or list(ALL_CLIENT_PROTOCOLS)
                        srv_map = {k: list(v) for k, v in (c.server_protocols or {}).items()}
                        if not srv_map:
                            for sid in all_server_ids:
                                srv_map[sid] = [] if sid == srv.id else base_protos
                        else:
                            srv_map[srv.id] = []
                        clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                        changed_ids.add(c.id)
        else:
            cascade = cascades_repo.get_cascade(payload.target_id)
            if not cascade:
                raise HTTPException(status_code=404, detail="Каскад не найден")
            c_key = f"cascade:{cascade.id}"
            was_pub = bool(cascade.publish_in_subscription)

            if payload.action == "enable":
                if not was_pub:
                    updated_c = cascades_repo.update_cascade(
                        cascade.id,
                        CascadeUpdate(publish_in_subscription=True),
                    )
                    if updated_c:
                        cascade = updated_c
                    if cascade.status == "active" and cascade.enabled:
                        with suppress(Exception):
                            await apply_cascade_live(cascade.id)
                            cascade = cascades_repo.get_cascade(cascade.id) or cascade
                for c in all_clients:
                    is_selected = c.id in selected_id_set
                    srv_map = {k: list(v) for k, v in (c.server_protocols or {}).items()}
                    if is_selected:
                        if "vless_xhttp" not in srv_map.get(c_key, []):
                            srv_map[c_key] = ["vless_xhttp"]
                            clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                            changed_ids.add(c.id)
                        elif not was_pub:
                            changed_ids.add(c.id)
                    elif payload.scope == "selected" and not was_pub:
                        srv_map[c_key] = []
                        clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                updated_cascade_dump = cascade.model_dump()
            else:
                if payload.scope == "all":
                    updated_c = cascades_repo.update_cascade(
                        cascade.id,
                        CascadeUpdate(publish_in_subscription=False),
                    )
                    if updated_c:
                        cascade = updated_c
                    for c in all_clients:
                        srv_map = {k: list(v) for k, v in (c.server_protocols or {}).items()}
                        if srv_map.get(c_key):
                            srv_map[c_key] = []
                            clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                        changed_ids.add(c.id)
                else:
                    for c in all_clients:
                        if c.id not in selected_id_set:
                            continue
                        srv_map = {k: list(v) for k, v in (c.server_protocols or {}).items()}
                        srv_map[c_key] = []
                        clients_repo.update_client(c.id, ClientUpdate(server_protocols=srv_map))
                        changed_ids.add(c.id)
                updated_cascade_dump = cascade.model_dump()

        after_sig = clients_repo.compute_runtime_config_signature()
        target_publish_ids = None if payload.scope == "all" else (changed_ids or selected_id_set)
        sync_res = await _sync_connected_servers(
            restart_services=(before_sig != after_sig),
            only_client_ids=target_publish_ids,
        )
        return {
            "ok": True,
            "affected_clients": len(changed_ids) if changed_ids else len(selected_id_set),
            "total_clients": len(all_clients),
            "multi_server_ids": updated_multi_ids,
            "cascade": updated_cascade_dump,
            "sync": sync_res,
        }

    @app.get("/api/clients/{client_id}", response_model=ClientRead)
    async def get_client(client_id: str) -> ClientRead:
        client = clients_repo.get_client(client_id)
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        return client

    @app.patch("/api/clients/{client_id}", response_model=ClientRead)
    async def update_client(client_id: str, payload: ClientUpdate) -> ClientRead:
        before_sig = clients_repo.compute_runtime_config_signature()
        try:
            updated = clients_repo.update_client(client_id, payload)
        except ClientAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        after_sig = clients_repo.compute_runtime_config_signature()
        updated.sync = await _sync_connected_servers(
            restart_services=(before_sig != after_sig),
            only_client_ids={client_id},
        )
        return updated

    @app.post("/api/clients/{client_id}/renew", response_model=ClientRead)
    async def renew_client(client_id: str, payload: ClientRenewRequest) -> ClientRead:
        before_sig = clients_repo.compute_runtime_config_signature()
        updated = clients_repo.renew_client(client_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        after_sig = clients_repo.compute_runtime_config_signature()
        updated.sync = await _sync_connected_servers(
            restart_services=(before_sig != after_sig),
            only_client_ids={client_id},
        )
        return updated

    @app.get("/api/clients/{client_id}/renewals", response_model=list[RenewalLogRead])
    async def list_client_renewals(client_id: str) -> list[RenewalLogRead]:
        if not clients_repo.get_client(client_id):
            raise HTTPException(status_code=404, detail="Клиент не найден")
        return clients_repo.list_renewals(client_id)

    @app.delete("/api/clients/{client_id}")
    async def delete_client(client_id: str) -> dict[str, Any]:
        before_sig = clients_repo.compute_runtime_config_signature()
        deleted = clients_repo.delete_client(client_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        after_sig = clients_repo.compute_runtime_config_signature()
        sync_result = await _sync_connected_servers(restart_services=(before_sig != after_sig))
        return {"deleted": True, "sync": sync_result}

    @app.get("/api/clients/{client_id}/amneziawg")
    async def get_client_amneziawg(
        client_id: str,
        server_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        client = clients_repo.get_client(client_id)
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        srv = repo.get_server(server_id) if server_id else (repo.list_servers()[0] if repo.list_servers() else None)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не выбран")
        local_port = tunnels.get_local_port(srv.id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="Откройте SSH-туннель на Dashboard")
        endpoint = srv.domain or srv.host or srv.ssh_alias
        try:
            return await proxy.request(
                local_port,
                "GET",
                f"api/clients/{client_id}/amneziawg",
                params={"endpoint": endpoint},
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/servers/{server_id}/decoy")
    async def get_server_decoy(server_id: str) -> Any:
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            return await proxy.request(local_port, "GET", "api/decoy/presets")
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/servers/{server_id}/decoy")
    async def apply_server_decoy(server_id: str, payload: DecoyApplyRequest) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "decoy")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            return await proxy.request(
                local_port,
                "POST",
                "api/decoy/apply",
                json_body=payload.model_dump(),
                timeout_override=30.0,
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/servers/{server_id}/services/{service_name}/toggle")
    async def toggle_server_service(
        server_id: str, service_name: str, payload: ToggleServiceRequest
    ) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        if service_name == "gateway":
            _guard_ld(srv, "gateway")
        if service_name == "https_proxy":
            _guard_ld(srv, "ufw")
        try:
            res = await proxy.request(
                local_port,
                "POST",
                f"api/services/{service_name}/toggle",
                json_body={"enabled": payload.enabled},
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        if service_name == "https_proxy":
            try:
                stack = await proxy.request(local_port, "GET", "api/stack/config")
                hp_port = int(stack.get("xray", {}).get("https_proxy_port") or 18443)
                ufw_res = await sync_ufw_port_via_ssh(
                    srv.ssh_alias,
                    port=hp_port,
                    allow=payload.enabled,
                    proto="tcp",
                )
                res["ufw"] = ufw_res
            except Exception as exc:
                res["ufw"] = {"updated": False, "error": str(exc)}
        return res

    @app.post("/api/servers/{server_id}/tools/scan-sni")
    async def scan_server_sni(server_id: str, payload: ScanSniRequest) -> Any:
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            return await proxy.request(
                local_port,
                "POST",
                "api/tools/scan-sni",
                json_body={"extra_domains": payload.extra_domains},
                timeout_override=45.0,
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/servers/{server_id}/tools/apply-sni")
    async def apply_server_sni(server_id: str, payload: ApplySniRequest) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "apply_sni", requested_name=payload.reality_sni)
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        clean_sni = payload.reality_sni.strip().lower()
        try:
            await proxy.request(
                local_port,
                "PUT",
                "api/stack/config",
                json_body={
                    "gateway": {"reality_sni": clean_sni},
                    "xray": {"reality_sni": clean_sni},
                },
            )
            await proxy.request(local_port, "POST", "api/stack/deploy", timeout_override=120.0)
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        published = await _publish_all_subscriptions(server_id)
        return {"ok": True, "reality_sni": clean_sni, "published_subscriptions": published}

    @app.get("/api/servers/{server_id}/tools/bbr")
    async def get_server_bbr(server_id: str) -> Any:
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            return await proxy.request(local_port, "GET", "api/tools/bbr")
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/servers/{server_id}/tools/bbr/enable")
    async def enable_server_bbr(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "bbr")
        try:
            return await enable_bbr_via_ssh(srv.ssh_alias)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/servers/{server_id}/tools/bbr/disable")
    async def disable_server_bbr(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "bbr")
        try:
            return await disable_bbr_via_ssh(srv.ssh_alias)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/backups/unattached", response_model=list[BackupRead])
    async def list_unattached_backups() -> list[BackupRead]:
        return backups_repo.list_unattached(backups_root)

    @app.post("/api/servers/{server_id}/backups/{backup_id}/attach", response_model=BackupRead)
    async def attach_server_backup(server_id: str, backup_id: str) -> BackupRead:
        if not repo.get_server(server_id):
            raise HTTPException(status_code=404, detail="Сервер не найден")
        attached, error = backups_repo.attach_backup(backup_id, server_id)
        if attached is None:
            raise HTTPException(status_code=404, detail=error or "Бэкап не найден")
        if error:
            raise HTTPException(status_code=409, detail=error)
        return attached

    @app.get("/api/servers/{server_id}/backups", response_model=list[BackupRead])
    async def list_server_backups(server_id: str) -> list[BackupRead]:
        if not repo.get_server(server_id):
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return backups_repo.list_backups(server_id)

    @app.post("/api/servers/{server_id}/backups", response_model=BackupRead, status_code=201)
    async def create_server_backup(server_id: str) -> BackupRead:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            archive = await proxy.download_bytes(local_port, "api/backup/archive")
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        from datetime import timezone
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backups_root.mkdir(parents=True, exist_ok=True)
        os.chmod(backups_root, 0o700)
        target_dir = backups_root / server_id
        target_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(target_dir, 0o700)
        archive_file = target_dir / f"{srv.ssh_alias}-{ts}.tar.gz"
        archive_file.write_bytes(archive)
        os.chmod(archive_file, 0o600)
        return backups_repo.create_backup(
            server_id, str(archive_file), len(archive), ssh_alias=srv.ssh_alias
        )

    @app.post("/api/servers/{server_id}/backups/{backup_id}/restore")
    async def restore_server_backup(server_id: str, backup_id: str) -> dict[str, Any]:
        restore_srv = repo.get_server(server_id)
        if restore_srv:
            _guard_ld(restore_srv, "restore")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        rec = backups_repo.get_backup(backup_id)
        if not rec or rec.server_id != server_id:
            raise HTTPException(status_code=404, detail="Бэкап не найден")
        from pathlib import Path
        file_path = Path(rec.archive_path)
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="Файл бэкапа отсутствует на диске")
        try:
            res = await proxy.upload_bytes(
                local_port, "api/backup/restore", file_path.read_bytes()
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return res

    @app.delete("/api/servers/{server_id}/backups/{backup_id}")
    async def delete_server_backup(server_id: str, backup_id: str) -> dict[str, bool]:
        rec = backups_repo.get_backup(backup_id)
        if not rec or rec.server_id != server_id:
            raise HTTPException(status_code=404, detail="Бэкап не найден")
        from pathlib import Path
        p = Path(rec.archive_path)
        if p.is_file():
            p.unlink(missing_ok=True)
        backups_repo.delete_backup(backup_id)
        return {"deleted": True}

    @app.get("/api/clients/{client_id}/export", response_model=SubscriptionBundle)
    async def export_client_bundle(
        client_id: str,
        server_id: str | None = Query(default=None),
    ) -> SubscriptionBundle:
        client = clients_repo.get_client(client_id)
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")

        srv = repo.get_server(server_id) if server_id else None
        if srv is None:
            all_servers = repo.list_servers()
            srv = all_servers[0] if all_servers else None

        return await _build_export_for_client(client, srv)

    # --- Routing / Anti-RKN Split Tunneling ---

    @app.get("/api/routing/categories", response_model=list[RoutingCategory])
    async def get_routing_categories() -> list[RoutingCategory]:
        return list_routing_categories()

    @app.get("/api/routing/profile", response_model=RoutingProfileRead)
    async def get_routing_profile() -> RoutingProfileRead:
        return routing_repo.get_profile()

    @app.put("/api/routing/profile", response_model=RoutingProfileRead)
    async def update_routing_profile(payload: RoutingProfileUpdate) -> RoutingProfileRead:
        saved = routing_repo.save_profile(payload)
        for srv in repo.list_servers():
            if tunnels.get_local_port(srv.id) is not None:
                await _publish_all_subscriptions(srv.id)
        return saved

    @app.get("/api/routing/preview")
    async def preview_routing() -> dict[str, Any]:
        profile = routing_repo.get_profile()
        happ_json, happ_deeplink = render_happ_routing(profile)
        return {
            "profile": profile.model_dump(),
            "xkeen_05_routing_json": render_xkeen_05_routing(profile),
            "happ_routing_json": happ_json,
            "happ_routing_deeplink": happ_deeplink,
        }

    # --- Cascade Chains (Server 1 Entry -> Server 2 Exit + Backup Failover) ---

    @app.get("/api/cascades", response_model=list[CascadeRead])
    async def list_cascades() -> list[CascadeRead]:
        return cascades_repo.list_cascades()

    @app.post("/api/cascades", response_model=CascadeRead, status_code=201)
    async def create_cascade(payload: CascadeCreate) -> CascadeRead:
        if not repo.get_server(payload.entry_server_id):
            raise HTTPException(status_code=404, detail="Входной сервер (Сервер 1) не найден")
        if not repo.get_server(payload.exit_server_id):
            raise HTTPException(status_code=404, detail="Выходной сервер (Сервер 2) не найден")
        if payload.backup_exit_server_id and not repo.get_server(payload.backup_exit_server_id):
            raise HTTPException(status_code=404, detail="Резервный выходной сервер не найден")
        try:
            return cascades_repo.create_cascade(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/cascades/{cascade_id}", response_model=CascadeRead)
    async def update_cascade(cascade_id: str, payload: CascadeUpdate) -> CascadeRead:
        before = cascades_repo.get_cascade(cascade_id)
        if not before:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        if payload.entry_server_id and not repo.get_server(payload.entry_server_id):
            raise HTTPException(status_code=404, detail="Входной сервер (Сервер 1) не найден")
        if payload.exit_server_id and not repo.get_server(payload.exit_server_id):
            raise HTTPException(status_code=404, detail="Выходной сервер (Сервер 2) не найден")
        if payload.backup_exit_server_id and not repo.get_server(payload.backup_exit_server_id):
            raise HTTPException(status_code=404, detail="Резервный выходной сервер не найден")
        try:
            updated = cascades_repo.update_cascade(cascade_id, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        if before.status == "active" and payload.enabled is False:
            disabled, _ = await _disable_cascade_on_entry_server(before)
            if disabled:
                updated = cascades_repo.set_status(cascade_id, "ready") or updated
        elif (
            before.status == "active"
            and not before.publish_in_subscription
            and updated.publish_in_subscription
            and updated.enabled
        ):
            with suppress(Exception):
                await apply_cascade_live(cascade_id)
                updated = cascades_repo.get_cascade(cascade_id) or updated
                return updated
        if before.status == "active" and (
            before.publish_in_subscription or updated.publish_in_subscription
        ):
            if (
                payload.subscription_label is not None
                or payload.publish_in_subscription is not None
                or payload.enabled is not None
                or payload.entry_failover_enabled is not None
            ):
                with suppress(Exception):
                    await _republish_all_connected_subscriptions()
        return updated

    def _collect_cascade_exit_ids(cascade: CascadeRead) -> list[str]:
        exit_ids: list[str] = [cascade.exit_server_id]
        if cascade.backup_exit_server_id and cascade.backup_exit_server_id not in exit_ids:
            exit_ids.append(cascade.backup_exit_server_id)
        for sid in (cascade.service_routes or {}).values():
            if sid and sid != cascade.entry_server_id and sid not in exit_ids:
                exit_ids.append(sid)
        return exit_ids

    async def _cleanup_unused_cascade_exits(
        cascade: CascadeRead,
        *,
        exclude_cascade_id: str,
    ) -> tuple[list[str], list[str], list[str]]:
        """Clear cascade_bridge_uuid on exit nodes no longer used by any active cascade.

        The third list is the exits that still need the cleanup. Callers keep a retry for them.
        """
        still_used_exits: set[str] = set()
        for other in cascades_repo.list_cascades():
            if other.id == exclude_cascade_id or other.status != "active":
                continue
            still_used_exits.update(_collect_cascade_exit_ids(other))

        all_servers = {s.id: s for s in repo.list_servers()}
        cleaned: list[str] = []
        warnings: list[str] = []
        failed: list[str] = []
        for sid in _collect_cascade_exit_ids(cascade):
            if sid in still_used_exits:
                continue
            srv = all_servers.get(sid)
            if not srv:
                continue
            lp = tunnels.get_local_port(srv.id)
            if lp is None:
                st = await _connect_server_tunnel(srv, sync_if_needed=False)
                if st.state == "connected" and st.local_port is not None and st.agent_healthy:
                    lp = st.local_port
            if lp is None:
                warnings.append(f"Выходной сервер «{srv.name}» недоступен: cascade_bridge_uuid не очищен")
                failed.append(srv.id)
                continue
            try:
                await proxy.request(
                    lp,
                    "PUT",
                    "api/stack/config",
                    json_body={"xray": {"cascade_bridge_uuid": ""}},
                )
                await proxy.request(
                    lp,
                    "POST",
                    "api/services/xray/action",
                    json_body={"action": "restart"},
                )
                cleaned.append(srv.id)
            except AgentProxyError as exc:
                warnings.append(f"Не удалось очистить cascade_bridge_uuid на «{srv.name}»: {exc.detail}")
                failed.append(srv.id)
        return cleaned, warnings, failed

    def _cascade_role(cascade: Any, server_id: str) -> str | None:
        if cascade.entry_server_id == server_id:
            return "entry"
        if cascade.exit_server_id == server_id:
            return "exit"
        if cascade.backup_exit_server_id == server_id:
            return "backup"
        if server_id in (cascade.service_routes or {}).values():
            return "service"
        return None

    def _queue_exit_cleanups(failed_ids: list[str], *, skip_server_id: str = "") -> list[str]:
        queued: list[str] = []
        for sid in failed_ids:
            if sid and sid != skip_server_id:
                cleanups_repo.enqueue(sid, "clear_cascade_exit")
                queued.append(sid)
        return queued

    async def _settle_cascades_for_removed_server(server_id: str) -> dict[str, Any]:
        """Use the cascade teardown before the server card and its cascade rows disappear."""
        dependencies: list[dict[str, str]] = []
        warnings: list[str] = []
        queued: list[dict[str, str]] = []
        for cascade in cascades_repo.list_cascades():
            role = _cascade_role(cascade, server_id)
            if role is None:
                continue
            dependencies.append(
                {
                    "cascade_id": cascade.id,
                    "name": cascade.name,
                    "role": role,
                    "status": cascade.status,
                }
            )
            if cascade.status != "active":
                continue
            if role == "entry":
                _cleaned, exit_warnings, failed = await _cleanup_unused_cascade_exits(
                    cascade, exclude_cascade_id=cascade.id
                )
                warnings.extend(exit_warnings)
                for sid in _queue_exit_cleanups(failed, skip_server_id=server_id):
                    queued.append({"server_id": sid, "action": "clear_cascade_exit"})
                continue
            disabled, entry_warnings = await _disable_cascade_on_entry_server(cascade)
            warnings.extend(entry_warnings)
            if not disabled and cascade.entry_server_id != server_id:
                cleanups_repo.enqueue(cascade.entry_server_id, "clear_cascade_entry")
                queued.append(
                    {"server_id": cascade.entry_server_id, "action": "clear_cascade_entry"}
                )
                continue
            if disabled:
                _cleaned, exit_warnings, failed = await _cleanup_unused_cascade_exits(
                    cascade, exclude_cascade_id=cascade.id
                )
                warnings.extend(exit_warnings)
                for sid in _queue_exit_cleanups(failed, skip_server_id=server_id):
                    queued.append({"server_id": sid, "action": "clear_cascade_exit"})
        return {"dependencies": dependencies, "warnings": warnings, "queued": queued}

    async def _flush_remote_cleanups(only_server_id: str | None = None) -> None:
        for job in cleanups_repo.list_pending():
            if only_server_id is not None and job["server_id"] != only_server_id:
                continue
            port = tunnels.get_local_port(job["server_id"])
            if port is None:
                continue
            try:
                if job["action"] == "clear_cascade_exit":
                    await proxy.request(
                        port,
                        "PUT",
                        "api/stack/config",
                        json_body={"xray": {"cascade_bridge_uuid": ""}},
                    )
                    await proxy.request(
                        port,
                        "POST",
                        "api/services/xray/action",
                        json_body={"action": "restart"},
                    )
                elif job["action"] == "clear_cascade_entry":
                    await proxy.request(
                        port,
                        "POST",
                        "api/cascade/clear",
                        timeout_override=60.0,
                    )
                else:
                    continue
            except AgentProxyError as exc:
                cleanups_repo.record_failure(job["id"], exc.detail)
                continue
            cleanups_repo.delete(job["id"])

    async def _disable_cascade_on_entry_server(cascade: CascadeRead) -> tuple[bool, list[str]]:
        """Switch the entry node back to direct routing, before its bridge UUID is revoked on the exits.

        Returns ``(done, warnings)``. ``done`` is False only while the node still runs the cascade:
        the exits must then keep accepting the bridge and the cascade record has to stay, since it is
        the only handle left to tear the live one down.
        """
        entry_srv = repo.get_server(cascade.entry_server_id)
        if not entry_srv:
            # Unreachable through the API (cascades are deleted together with their entry server).
            return True, ["Входной сервер не найден в панели: каскад на нём не отключён"]
        entry_port = tunnels.get_local_port(entry_srv.id)
        if entry_port is None:
            st = await _connect_server_tunnel(entry_srv, sync_if_needed=False)
            if st.state == "connected" and st.local_port is not None and st.agent_healthy:
                entry_port = st.local_port
        if entry_port is None:
            return False, [f"Входной сервер «{entry_srv.name}» недоступен: каскад не отключён на нём"]
        try:
            clear_path = (
                f"api/cascade/clear?cascade_id={cascade.id}"
                if cascade.publish_in_subscription
                else "api/cascade/clear"
            )
            await proxy.request(
                local_port=entry_port,
                method="POST",
                path=clear_path,
                timeout_override=60.0,
            )
        except AgentProxyError as exc:
            return False, [
                f"Не удалось отключить каскад на входном сервере «{entry_srv.name}»: {exc.detail}"
            ]
        return True, []

    @app.delete("/api/cascades/{cascade_id}")
    async def delete_cascade(cascade_id: str) -> dict[str, Any]:
        existing = cascades_repo.get_cascade(cascade_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        cleaned_exits: list[str] = []
        cleanup_warnings: list[str] = []
        if existing.status == "active":
            # The entry node has to stop routing through the bridge before the exits stop accepting it;
            # the other order leaves the entry forwarding into a blackhole.
            disabled, entry_warnings = await _disable_cascade_on_entry_server(existing)
            if not disabled:
                raise HTTPException(
                    status_code=502,
                    detail="; ".join(
                        [
                            *entry_warnings,
                            "Выходные серверы не изменены. Каскад не удалён — повторите, "
                            "когда входной сервер будет доступен.",
                        ]
                    ),
                )
            cleanup_warnings.extend(entry_warnings)
            cleaned_exits, exit_warnings, failed_exits = await _cleanup_unused_cascade_exits(
                existing,
                exclude_cascade_id=cascade_id,
            )
            cleanup_warnings.extend(exit_warnings)
            _queue_exit_cleanups(failed_exits)
        deleted = cascades_repo.delete_cascade(cascade_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        if existing.status == "active" and existing.publish_in_subscription:
            with suppress(Exception):
                await _republish_all_connected_subscriptions()
        return {
            "deleted": True,
            "cleaned_exit_servers": cleaned_exits,
            "queued_cleanups": [
                job for job in cleanups_repo.list_pending()
            ],
            "warnings": cleanup_warnings,
        }

    @app.get("/api/cascades/{cascade_id}/preview")
    async def preview_cascade(cascade_id: str) -> dict[str, Any]:
        cascade = cascades_repo.get_cascade(cascade_id)
        if not cascade:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        all_servers = {s.id: s for s in repo.list_servers()}
        entry_srv = all_servers.get(cascade.entry_server_id)
        exit_srv = all_servers.get(cascade.exit_server_id)
        backup_srv = (
            all_servers.get(cascade.backup_exit_server_id)
            if cascade.backup_exit_server_id
            else None
        )
        return {
            "cascade": cascade.model_dump(),
            "entry_xray_config_json": render_cascade_entry_config(
                cascade,
                entry_srv,
                exit_srv,
                backup_srv,
                extra_servers=all_servers,
            ),
        }

    @app.post("/api/cascades/{cascade_id}/apply")
    async def apply_cascade_live(cascade_id: str) -> dict[str, Any]:
        cascade = cascades_repo.get_cascade(cascade_id)
        if not cascade:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        if cascade.transport != "vless_reality":
            raise HTTPException(
                status_code=400,
                detail="Живое применение сейчас поддерживается для транспорта VLESS + REALITY",
            )

        all_servers = {s.id: s for s in repo.list_servers()}
        entry_srv = all_servers.get(cascade.entry_server_id)
        if not entry_srv:
            raise HTTPException(status_code=404, detail="Входной сервер (Сервер 1) не найден")

        # Dedicated service UUID for inter-node cascade tunnel (never tied to a user client or quota)
        bridge_saved = settings_repo.get_json("cascade_bridge") or {}
        bridge_uuid = str(bridge_saved.get("vless_uuid") or "").strip()
        if not bridge_uuid:
            bridge_uuid = str(uuid.uuid4())
            settings_repo.set_json("cascade_bridge", {"vless_uuid": bridge_uuid})

        async def _ensure_port(srv: ServerRead) -> int:
            lp = tunnels.get_local_port(srv.id)
            if lp is not None:
                return lp
            st = await _connect_server_tunnel(srv, sync_if_needed=False)
            if st.state != "connected" or st.local_port is None or not st.agent_healthy:
                raise HTTPException(
                    status_code=503,
                    detail=f"Не удалось подключиться к серверу «{srv.name}»: {st.last_error or 'туннель не открыт'}",
                )
            return st.local_port

        entry_port = await _ensure_port(entry_srv)

        # Gather unique exit server IDs (primary + backup + any specialized service routes)
        exit_ids: list[str] = [cascade.exit_server_id]
        if cascade.backup_exit_server_id and cascade.backup_exit_server_id not in exit_ids:
            exit_ids.append(cascade.backup_exit_server_id)
        for sid in (cascade.service_routes or {}).values():
            if sid and sid != cascade.entry_server_id and sid not in exit_ids:
                exit_ids.append(sid)

        exit_specs: dict[str, LiveExitSpec] = {}
        for sid in exit_ids:
            srv = all_servers.get(sid)
            if not srv:
                raise HTTPException(status_code=404, detail=f"Выходной сервер {sid} не найден")
            lp = await _ensure_port(srv)
            try:
                stack = await proxy.request(lp, "GET", "api/stack/config")
            except AgentProxyError as exc:
                raise HTTPException(
                    status_code=502,
                    detail=f"Не удалось прочитать конфиг выходного сервера «{srv.name}»: {exc.detail}",
                ) from exc
            gw = stack.get("gateway", {})
            xr = stack.get("xray", {})
            if str(xr.get("cascade_bridge_uuid") or "").strip() != bridge_uuid:
                updated_stack = copy.deepcopy(stack)
                updated_stack.setdefault("xray", {})["cascade_bridge_uuid"] = bridge_uuid
                try:
                    await proxy.request(
                        lp,
                        "PUT",
                        "api/stack/config",
                        json_body=updated_stack,
                    )
                    await proxy.request(
                        lp,
                        "POST",
                        "api/services/xray/action",
                        json_body={"action": "restart"},
                    )
                except AgentProxyError as exc:
                    raise HTTPException(
                        status_code=502,
                        detail=f"Не удалось прописать служебный UUID каскада на «{srv.name}»: {exc.detail}",
                    ) from exc
            pbk = str(xr.get("reality_public_key") or "").strip()
            if not pbk:
                raise HTTPException(
                    status_code=400,
                    detail=f"На сервере «{srv.name}» ещё не сгенерирован ключ Xray REALITY. Сначала разверните стек.",
                )
            self_steal = bool(gw.get("self_steal_active", False))
            host = (srv.domain or srv.host or srv.ssh_alias).strip()
            sni = (
                (gw.get("domain") or host)
                if self_steal
                else (xr.get("reality_sni") or xr.get("xhttp_sni") or host)
            )
            exit_specs[sid] = LiveExitSpec(
                server_id=srv.id,
                server_name=srv.name,
                host=host,
                vless_uuid=bridge_uuid,
                reality_public_key=pbk,
                reality_short_id=str(xr.get("reality_short_id") or ""),
                reality_sni=str(sni),
                utls_fingerprint=str(xr.get("utls_fingerprint") or "firefox"),
                port=443,
                transport="tcp",
                xhttp_path=str(xr.get("path") or "/xhttp"),
                xhttp_mode=str(xr.get("xhttp_mode") or "auto"),
                xhttp_padding_bytes=str(xr.get("xhttp_padding_bytes") or "100-1000"),
                self_steal_active=self_steal,
            )

        live_payload = build_live_cascade_payload(
            cascade,
            exit_specs,
            isolated_inbound=bool(cascade.publish_in_subscription),
        )
        try:
            agent_res = await proxy.request(
                local_port=entry_port,
                method="POST",
                path="api/cascade/apply",
                json_body=live_payload,
                timeout_override=60.0,
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        updated = cascades_repo.set_status(cascade_id, "active")
        republished_ok = 0
        republished_total = 0
        if cascade.publish_in_subscription:
            with suppress(Exception):
                await _sync_single_server(entry_srv, restart_services=True)
            with suppress(Exception):
                republished_ok, republished_total = await _republish_all_connected_subscriptions()
        return {
            "ok": True,
            "cascade": updated.model_dump() if updated else cascade.model_dump(),
            "agent": agent_res,
            "republished_servers": republished_ok,
            "total_servers": republished_total,
            "message": (
                f"Каскад «{cascade.name}» применён на «{entry_srv.name}» и добавлен в подписки"
                if cascade.publish_in_subscription
                else f"Каскад «{cascade.name}» применён на сервере «{entry_srv.name}»"
            ),
        }

    @app.post("/api/cascades/{cascade_id}/clear")
    async def clear_cascade_live(cascade_id: str) -> dict[str, Any]:
        cascade = cascades_repo.get_cascade(cascade_id)
        if not cascade:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        entry_srv = repo.get_server(cascade.entry_server_id)
        if not entry_srv:
            raise HTTPException(status_code=404, detail="Входной сервер (Сервер 1) не найден")

        entry_port = tunnels.get_local_port(entry_srv.id)
        if entry_port is None:
            st = await _connect_server_tunnel(entry_srv, sync_if_needed=False)
            if st.state != "connected" or st.local_port is None or not st.agent_healthy:
                raise HTTPException(
                    status_code=503,
                    detail=f"Не удалось подключиться к серверу «{entry_srv.name}»: {st.last_error or 'туннель не открыт'}",
                )
            entry_port = st.local_port

        try:
            clear_path = (
                f"api/cascade/clear?cascade_id={cascade_id}"
                if cascade.publish_in_subscription
                else "api/cascade/clear"
            )
            agent_res = await proxy.request(
                local_port=entry_port,
                method="POST",
                path=clear_path,
                timeout_override=60.0,
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        updated = cascades_repo.set_status(cascade_id, "ready")
        if cascade.entry_failover_active:
            updated = cascades_repo.set_entry_failover_active(cascade_id, False) or updated
        cleaned_exits, cleanup_warnings, failed_exits = await _cleanup_unused_cascade_exits(
            cascade,
            exclude_cascade_id=cascade_id,
        )
        _queue_exit_cleanups(failed_exits)
        republished_ok = 0
        republished_total = 0
        if cascade.publish_in_subscription:
            with suppress(Exception):
                republished_ok, republished_total = await _republish_all_connected_subscriptions()
        return {
            "ok": True,
            "cascade": updated.model_dump() if updated else cascade.model_dump(),
            "agent": agent_res,
            "cleaned_exit_servers": cleaned_exits,
            "warnings": cleanup_warnings,
            "republished_servers": republished_ok,
            "total_servers": republished_total,
            "message": f"Каскад «{cascade.name}» отключён на сервере «{entry_srv.name}»",
        }

    @app.post("/api/cascades/{cascade_id}/failover")
    async def toggle_cascade_failover(
        cascade_id: str,
        payload: CascadeFailoverRequest,
    ) -> dict[str, Any]:
        cascade = cascades_repo.get_cascade(cascade_id)
        if not cascade:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        updated = cascades_repo.set_entry_failover_active(cascade_id, payload.active)
        if not updated:
            raise HTTPException(status_code=404, detail="Каскад не найден")
        republished_ok = 0
        republished_total = 0
        if updated.publish_in_subscription:
            with suppress(Exception):
                republished_ok, republished_total = await _republish_all_connected_subscriptions()
        return {
            "ok": True,
            "cascade": updated.model_dump(),
            "republished_servers": republished_ok,
            "total_servers": republished_total,
            "message": (
                f"Каскад «{updated.name}» переключён на прямой резерв ({updated.exit_server_name})"
                if payload.active
                else f"Каскад «{updated.name}» возвращён в штатный режим ({updated.entry_server_name} → {updated.exit_server_name})"
            ),
        }

    # --- Ad-hoc subscription builder ---

    @app.post("/api/subscriptions/build", response_model=SubscriptionBundle)
    async def build_subscription(payload: SubscriptionRequest) -> SubscriptionBundle:
        bundle = build_subscription_bundle(payload, routing_repo.get_profile())
        if not bundle.uris:
            raise HTTPException(
                status_code=400,
                detail="Нужно указать параметры хотя бы одного протокола (VLESS REALITY или Hysteria2)",
            )
        return bundle

    # --- Security audit, safe SSH port change & Doctor auto-fix ---

    async def _resolve_server_ufw_udp_rules(
        server_id: str,
        *,
        local_port: int | None = None,
        require_open_tunnel: bool = True,
    ) -> tuple[list[int], list[str]]:
        """Query agent stack config over open tunnel for actual UDP ports and port-hopping range (P1)."""
        lp = local_port if local_port is not None else tunnels.get_local_port(server_id)
        if lp is None:
            if require_open_tunnel:
                raise HTTPException(
                    status_code=409,
                    detail="Для безопасного hardening сначала откройте SSH-туннель к серверу, чтобы прочитать фактические UDP-порты Hysteria2 и AmneziaWG.",
                )
            return [443, 51820], []
        try:
            stack_cfg = await proxy.request(lp, "GET", "api/stack/config", timeout_override=8.0)
        except AgentProxyError as exc:
            if require_open_tunnel:
                raise HTTPException(
                    status_code=502,
                    detail=f"Не удалось прочитать порты стека с агента перед hardening: {exc.detail}",
                ) from exc
            return [443, 51820], []
        ports: list[int] = []
        ranges: list[str] = []
        hy2 = stack_cfg.get("hysteria2") or {}
        if hy2.get("enabled", True):
            if isinstance(hy2.get("listen_port"), int):
                ports.append(int(hy2["listen_port"]))
            hop = str(hy2.get("port_hopping") or "").strip()
            if hop:
                ranges.append(hop)
        awg = stack_cfg.get("amneziawg") or {}
        if awg.get("enabled", True) and isinstance(awg.get("listen_port"), int):
            ports.append(int(awg["listen_port"]))
        if not ports:
            ports = [443, 51820]
        return sorted(set(ports)), ranges

    @app.get("/api/servers/{server_id}/security", response_model=ServerSecurityStatus)
    async def get_server_security(server_id: str) -> ServerSecurityStatus:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        return await check_vps_security_via_ssh(srv.ssh_alias)

    @app.post("/api/servers/{server_id}/security/harden")
    async def harden_server_security(server_id: str) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "harden")
        udp_ports, udp_ranges = await _resolve_server_ufw_udp_rules(
            server_id, require_open_tunnel=True
        )
        try:
            res = await harden_vps_via_ssh(
                srv.ssh_alias,
                udp_ports=udp_ports,
                udp_ranges=udp_ranges,
            )
            invalidate_security_cache(server_id)
            return res
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/servers/{server_id}/tools/stealth-tuning")
    async def apply_server_stealth_tuning(
        server_id: str, payload: StealthTuningRequest
    ) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "stealth")
        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")
        try:
            res = await proxy.request(
                local_port,
                "POST",
                "api/tools/stealth-tuning",
                json_body=payload.model_dump(exclude_none=True),
                timeout_override=30.0,
            )
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        published = await _publish_all_subscriptions(server_id)
        return {**res, "published_subscriptions": published}

    @app.post("/api/servers/{server_id}/security/ssh-port")
    async def change_server_ssh_port(
        server_id: str, payload: ChangeSshPortRequest
    ) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        _guard_ld(srv, "ssh_port")
        try:
            res = await change_ssh_port_via_ssh(
                srv.ssh_alias,
                new_port=payload.new_port,
                keep_old_port=payload.keep_old_port,
            )
            invalidate_security_cache(server_id)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/servers/{server_id}/doctor/fix")
    async def run_doctor_fix(server_id: str, payload: DoctorFixRequest) -> dict[str, Any]:
        srv = repo.get_server(server_id)
        if not srv:
            raise HTTPException(status_code=404, detail="Сервер не найден")

        action = payload.fix_action.strip()
        if action == "connect_tunnel":
            await _disconnect_server_tunnel(srv.id, manual=False)
            st = await _connect_server_tunnel(srv, sync_if_needed=False)
            if st.state != "connected" or not st.agent_healthy:
                raise HTTPException(
                    status_code=503,
                    detail=st.last_error or "Не удалось открыть SSH-туннель",
                )
            return {
                "ok": True,
                "action": action,
                "message": f"SSH-туннель открыт (127.0.0.1:{st.local_port})",
            }
        if action == "harden_vps":
            _guard_ld(srv, "harden")
            try:
                udp_ports, udp_ranges = await _resolve_server_ufw_udp_rules(
                    server_id, require_open_tunnel=True
                )
                res = await harden_vps_via_ssh(
                    srv.ssh_alias,
                    udp_ports=udp_ports,
                    udp_ranges=udp_ranges,
                )
                invalidate_security_cache(server_id)
                return {
                    "ok": bool(res.get("ok", True)),
                    "action": action,
                    "message": str(res.get("message", "Защита VPS усилена")),
                }
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        if action == "enable_bbr":
            _guard_ld(srv, "bbr")
            try:
                res = await enable_bbr_via_ssh(srv.ssh_alias)
                return {"ok": True, "action": action, "message": f"TCP BBR применён: {res.get('current')}"}
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc

        local_port = tunnels.get_local_port(server_id)
        if local_port is None:
            raise HTTPException(status_code=503, detail="SSH-туннель к серверу не открыт")

        try:
            if action == "deploy_stack":
                _guard_ld(srv, "deploy")
                res = await proxy.request(
                    local_port, "POST", "api/stack/deploy", timeout_override=240.0
                )
                return {"ok": True, "action": action, "message": res.get("message", "Стек развёрнут")}
            if action.startswith("restart_service:"):
                svc = action.split(":", 1)[1].strip()
                if svc not in {"gateway", "xray", "hysteria2", "amneziawg", "warp", "adguard"}:
                    raise HTTPException(status_code=400, detail=f"Неизвестный сервис: {svc}")
                if svc == "gateway":
                    _guard_ld(srv, "gateway")
                res = await proxy.request(
                    local_port,
                    "POST",
                    f"api/services/{svc}/action",
                    json_body={"action": "restart"},
                    timeout_override=60.0,
                )
                return {"ok": True, "action": action, "message": res.get("message", f"Сервис {svc} перезапущен")}
        except AgentProxyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        raise HTTPException(status_code=400, detail=f"Неподдерживаемое действие auto-fix: {action}")

    # --- Direct Keenetic / XKeen SSH deploy ---

    @app.get("/api/keenetic/profile", response_model=KeeneticProfile)
    async def get_keenetic_profile() -> KeeneticProfile:
        saved = settings_repo.get_json("keenetic_profile")
        return KeeneticProfile(**saved) if saved else KeeneticProfile()

    def _assert_keenetic_allowed(ssh_target: str) -> None:
        try:
            validate_keenetic_target(ssh_target)
        except ForbiddenTargetError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/keenetic/profile", response_model=KeeneticProfile)
    async def save_keenetic_profile(payload: KeeneticProfile) -> KeeneticProfile:
        _assert_keenetic_allowed(payload.ssh_target)
        settings_repo.set_json("keenetic_profile", payload.model_dump())
        return payload

    @app.post("/api/keenetic/test", response_model=KeeneticTestResult)
    async def test_keenetic_router() -> KeeneticTestResult:
        saved = settings_repo.get_json("keenetic_profile")
        profile = KeeneticProfile(**saved) if saved else KeeneticProfile()
        _assert_keenetic_allowed(profile.ssh_target)
        return await test_keenetic_connection(profile)

    @app.post("/api/keenetic/push", response_model=KeeneticPushResult)
    async def push_to_keenetic_router(payload: KeeneticPushRequest) -> KeeneticPushResult:
        saved = settings_repo.get_json("keenetic_profile")
        profile = KeeneticProfile(**saved) if saved else KeeneticProfile()
        _assert_keenetic_allowed(profile.ssh_target)

        outbounds_json: str | None = None
        routing_json: str | None = None

        if payload.push_outbounds:
            client = (
                clients_repo.get_client(payload.client_id)
                if payload.client_id
                else (clients_repo.list_clients()[0] if clients_repo.list_clients() else None)
            )
            if not client:
                raise HTTPException(
                    status_code=400,
                    detail="Нет клиентов для генерации 04_outbounds.json. Сначала создайте клиента.",
                )
            if not payload.server_id:
                raise HTTPException(
                    status_code=400,
                    detail="VPS не выбран. Отправка остановлена.",
                )
            srv = repo.get_server(payload.server_id)
            if srv is None:
                raise HTTPException(
                    status_code=400,
                    detail="Выбранный VPS не найден. Отправка остановлена.",
                )
            bundle = await _build_export_for_client(client, srv, aggregate_all=False)
            outbounds_json = bundle.xkeen_04_outbounds_json

        if payload.push_routing:
            routing_json = render_xkeen_05_routing(routing_repo.get_profile())

        return await push_xkeen_configs(
            profile,
            outbounds_json=outbounds_json,
            routing_json=routing_json,
        )

    # --- Bot API integration status & token management ---

    @app.get("/api/integrations/bot")
    async def get_bot_integration_status() -> dict[str, Any]:
        env_token = cfg.bot_api_token
        saved = settings_repo.get_json("bot_api") or {}
        db_token = str(saved.get("token") or "")
        effective = env_token or db_token
        masked = ""
        if effective:
            masked = f"{effective[:6]}••••{effective[-4:]}" if len(effective) >= 12 else "••••"
        all_clients = clients_repo.list_clients()
        return {
            "base_url": f"http://{cfg.host}:{cfg.port}/api/bot/v1",
            "token_configured": bool(effective),
            "token_source": "env" if env_token else ("db" if db_token else "none"),
            "token_preview": masked,
            "clients_total": len(all_clients),
            "clients_with_tg": sum(1 for c in all_clients if c.tg_id),
            "launchd_installed": (
                Path.home() / "Library/LaunchAgents/local.vpspanel.agent.plist"
            ).is_file(),
            "endpoints": [
                "GET /api/bot/v1/health",
                "GET /api/bot/v1/users",
                "GET /api/bot/v1/users/by-tg/{tg_id}",
                "POST /api/bot/v1/users",
                "POST /api/bot/v1/users/{client_id}/renew",
                "GET /api/bot/v1/users/expiring?within_days=3",
            ],
            "runtime": bot_manager.get_status(),
        }

    @app.get("/api/integrations/bot/runtime")
    async def get_bot_runtime_status() -> dict[str, Any]:
        await bot_manager.refresh_vps_indicators()
        return bot_manager.get_status()

    @app.put("/api/integrations/bot/config")
    async def save_bot_runtime_config(payload: BotConfigUpdate) -> dict[str, Any]:
        try:
            return bot_manager.save_config(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/integrations/bot/start")
    async def start_vpn_bot(payload: BotConfigUpdate | None = None) -> dict[str, Any]:
        try:
            return await bot_manager.start(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/integrations/bot/stop")
    async def stop_vpn_bot() -> dict[str, Any]:
        return await bot_manager.stop()

    @app.get("/api/integrations/bot/logs")
    async def get_vpn_bot_logs(lines: int = Query(default=80, ge=10, le=300)) -> dict[str, Any]:
        return {"lines": await bot_manager.get_logs(lines=lines)}

    @app.post("/api/integrations/bot/rotate-token")
    async def rotate_bot_token() -> dict[str, Any]:
        new_token = f"vps_{secrets.token_hex(20)}"
        settings_repo.set_json("bot_api", {"token": new_token})
        return {
            "ok": True,
            "token": new_token,
            "message": "Новый токен Bot API сгенерирован. Сохраните его сейчас — повторно целиком он не показывается.",
        }

    @app.post("/api/integrations/bot/disable-token")
    async def disable_bot_token() -> dict[str, Any]:
        settings_repo.set_json("bot_api", {"token": ""})
        return {"ok": True, "message": "Токен Bot API сброшен."}

    # Serve built mac-frontend/dist when running standalone (e.g. via macOS launchd)
    frontend_dist = Path(__file__).resolve().parent.parent.parent / "mac-frontend" / "dist"
    if (frontend_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

    return app


app = create_app()
