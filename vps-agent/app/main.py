from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Literal

import psutil
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError

from app.config import AgentSettings, get_agent_settings
from app.docker_ctl import DockerController
from app.doctor import DoctorReport, run_doctor_checks
from app.drivers import (
    DECOY_PRESETS,
    AdGuardDriver,
    AmneziaWGDriver,
    DriverStatus,
    GatewayDriver,
    Hysteria2Driver,
    ServiceDriver,
    WarpDriver,
    XrayDriver,
    ensure_awg_keys,
    resolve_decoy_template,
)
from app.runtime import (
    apply_hysteria2_port_hopping,
    deploy_compose_stack,
    ensure_letsencrypt_cert,
    ensure_reality_keys,
    ensure_selfsigned_cert,
    get_cert_pin_sha256,
    get_letsencrypt_cert_expiry_days,
    has_letsencrypt_cert,
    renew_letsencrypt_certs,
    mounted_file_matches,
    render_docker_compose,
    validate_domain,
)

logger = logging.getLogger("vpspanel.agent")
from app.state import (
    SAFE_CLIENT_NAME_RE,
    SAFE_HOSTNAME_RE,
    AgentState,
    CascadeApplyConfig,
    ClientRecord,
    StackConfig,
    StateStore,
)
from app.stats import ClientLiveStat, collect_and_accumulate_stats
from app.tools import (
    MAX_BACKUP_ARCHIVE_BYTES,
    SniProbeResult,
    create_backup_tar_gz,
    get_bbr_status,
    restore_backup_tar_gz,
    scan_sni_candidates,
)


class ClientCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    expires_at: str | None = None
    traffic_limit_bytes: int = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=500)


class ServiceActionRequest(BaseModel):
    action: Literal["start", "stop", "restart", "apply"]


class PublishSubscriptionRequest(BaseModel):
    sub_token: str = Field(..., min_length=8, max_length=64)
    base64_payload: str = Field(..., min_length=1)
    userinfo_header: str = ""
    profile_title: str = "GutPanel"
    routing_b64: str = ""
    max_devices: int = Field(default=0, ge=0, le=50)
    reload_nginx: bool = True


class PublishSubscriptionBatchRequest(BaseModel):
    items: list[PublishSubscriptionRequest] = Field(default_factory=list, max_length=2000)
    reload_nginx: bool = True


class IssueTlsRequest(BaseModel):
    domain: str = Field(..., min_length=3, max_length=255)
    email: str = Field(default="", max_length=255)


class IssueUnifiedTlsRequest(BaseModel):
    """Certificate for the panel-wide subscription domain, not the node's own domain."""

    domain: str = Field(..., min_length=3, max_length=255)
    email: str = Field(default="", max_length=255)


class SyncClientsRequest(BaseModel):
    clients: list[ClientRecord]
    restart_services: bool = True
    revision: int | None = Field(default=None, ge=0)


class ScanSniRequest(BaseModel):
    extra_domains: list[str] = Field(default_factory=list)


class ToggleServiceRequest(BaseModel):
    enabled: bool


class StealthTuningRequest(BaseModel):
    utls_fingerprint: Literal["chrome", "safari", "firefox"] | None = None
    rotate_xhttp_path: bool = False
    awg2_mimicry: bool | None = None
    awg_protocol_version: Literal["3.1", "1.5"] | None = None
    hysteria2_port_hopping: str | None = None
    block_bittorrent: bool | None = None
    block_ru_traffic: bool | None = None


class DecoyApplyRequest(BaseModel):
    template: Literal[
        "random",
        "cloud-platform",
        "design-studio",
        "logistics-hub",
        "dev-journal",
        "status-page",
        "custom",
    ] = "random"
    custom_html: str = Field(default="", max_length=250_000)


class DecoyUnifiedRequest(BaseModel):
    """Decoy site for the panel-wide unified subscription domain. Empty domain clears it."""

    domain: str = Field(default="", max_length=255)
    template: Literal[
        "random",
        "cloud-platform",
        "design-studio",
        "logistics-hub",
        "dev-journal",
        "status-page",
        "custom",
    ] = "random"
    custom_html: str = Field(default="", max_length=250_000)


# The 60s enforcement loop retries an apply it could not confirm no sooner than this. Without the pause a
# permanent failure (a container that never comes back, NGINX that refuses to reload) would restart
# client services every minute.
ENFORCE_RETRY_COOLDOWN_SECONDS = 600.0


def create_agent_app(settings: AgentSettings | None = None) -> FastAPI:
    cfg = settings or get_agent_settings()
    store = StateStore(cfg.data_dir)
    docker = DockerController(cfg.docker_binary)
    started_at = time.monotonic()

    gateway_driver = GatewayDriver(cfg.data_dir, docker)
    awg_driver = AmneziaWGDriver(cfg.data_dir, docker)
    warp_driver = WarpDriver(cfg.data_dir, docker)
    adguard_driver = AdGuardDriver(cfg.data_dir, docker)
    drivers: dict[str, ServiceDriver] = {
        "gateway": gateway_driver,
        "xray": XrayDriver(cfg.data_dir, docker),
        "hysteria2": Hysteria2Driver(cfg.data_dir, docker),
        "amneziawg": awg_driver,
        "warp": warp_driver,
        "adguard": adguard_driver,
    }

    def _reload_nginx() -> tuple[bool, str]:
        if not docker.is_available():
            return False, "Docker daemon недоступен"
        host_nginx = cfg.data_dir / "gateway" / "nginx.d" / "default.conf"
        if host_nginx.is_file():
            visible, why = mounted_file_matches(
                docker,
                "vpspanel-gateway-nginx",
                host_nginx,
                "/etc/nginx/conf.d/default.conf",
            )
            if not visible:
                return False, why
        test = docker._run(["exec", "vpspanel-gateway-nginx", "nginx", "-t"], timeout=8)
        if test.returncode != 0:
            err = (test.stderr or test.stdout or "nginx -t failed").strip()[-300:]
            return False, err
        proc = docker._run(["exec", "vpspanel-gateway-nginx", "nginx", "-s", "reload"], timeout=8)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "reload failed").strip()[-300:]
            return False, err
        return True, "ok"

    def _apply_nginx_config() -> tuple[bool, str]:
        """Reload nginx, or restart it when the container still has an older config file mounted."""
        host_nginx = cfg.data_dir / "gateway" / "nginx.d" / "default.conf"
        if host_nginx.is_file():
            visible, _why = mounted_file_matches(
                docker,
                "vpspanel-gateway-nginx",
                host_nginx,
                "/etc/nginx/conf.d/default.conf",
            )
            if not visible:
                return docker.action("vpspanel-gateway-nginx", "restart")
        test = docker._run(["exec", "vpspanel-gateway-nginx", "nginx", "-t"], timeout=8)
        if test.returncode != 0:
            err = (test.stderr or test.stdout or "nginx -t failed").strip()[-300:]
            return False, err
        reload_proc = docker._run(
            ["exec", "vpspanel-gateway-nginx", "nginx", "-s", "reload"],
            timeout=8,
        )
        if reload_proc.returncode != 0:
            err = (reload_proc.stderr or reload_proc.stdout or "reload failed").strip()[-300:]
            return False, err
        return True, "ok"

    def _restart_client_services(
        state: AgentState,
        *,
        restart_services: bool = True,
        only: list[str] | None = None,
    ) -> tuple[list[str], list[str], list[str], dict[str, str], bool]:
        """Restart enabled client-facing services and report per-service outcomes.

        Returns ``(restarted, failed, missing, results, services_applied)``. Configs are already written
        when this runs, so a service only counts as not applied when its restart was attempted and
        failed. An enabled service whose container does not exist goes to ``missing``: it cannot be
        restarted and retrying would never fix it, so it must not block ``applied``.
        ``only`` narrows the restart to the named services (retry of a partially failed apply).
        """
        enabled_names = [
            name for name in ("xray", "hysteria2", "amneziawg") if drivers[name].is_enabled(state)
        ]
        if only is not None:
            wanted = set(only)
            enabled_names = [name for name in enabled_names if name in wanted]
        restarted: list[str] = []
        failed: list[str] = []
        missing: list[str] = []
        results: dict[str, str] = {}
        if not enabled_names:
            return restarted, failed, missing, results, True
        if not restart_services:
            for name in enabled_names:
                results[name] = "skipped"
            return restarted, failed, missing, results, True
        if not docker.is_available():
            for name in enabled_names:
                failed.append(name)
                results[name] = "docker_unavailable"
            return restarted, failed, missing, results, False
        for name in enabled_names:
            drv = drivers[name]
            if drv.status(state).state == "missing":
                missing.append(name)
                results[name] = "container_missing"
                continue
            ok, msg = docker.action(drv.container_name, "restart")
            if ok:
                restarted.append(name)
                results[name] = "restarted"
            else:
                failed.append(name)
                results[name] = f"error: {(msg or 'restart failed')[:120]}"
        return restarted, failed, missing, results, len(failed) == 0

    def _maybe_auto_renew_tls() -> bool:
        """Renew Let's Encrypt certificate if fewer than 30 days remain (P3)."""
        if not docker.is_available():
            return False
        state = store.load()
        domain = state.stack.gateway.domain.strip()
        if not domain:
            return False
        days_left = get_letsencrypt_cert_expiry_days(cfg.data_dir, domain)
        if days_left is None or days_left >= 30:
            return False
        ok_renew, msg_renew = renew_letsencrypt_certs(
            data_dir=cfg.data_dir,
            host_data_dir=cfg.host_data_dir,
            docker=docker,
        )
        if not ok_renew:
            logger.warning("Автопродление TLS для %s не удалось: %s", domain, msg_renew)
            return False
        ok_nginx, err_nginx = _reload_nginx()
        ok_hy2 = True
        err_hy2 = ""
        if state.stack.hysteria2.enabled:
            ok_hy2, err_hy2 = docker.action("vpspanel-hysteria2", "restart")
        if not ok_nginx or not ok_hy2:
            logger.warning(
                "Сертификат TLS для %s продлён, но применение к сервисам неполное (nginx=%s %s, hy2=%s %s)",
                domain,
                ok_nginx,
                err_nginx,
                ok_hy2,
                err_hy2,
            )
            return False
        logger.info("Автопродление TLS для %s выполнено и применено успешно", domain)
        return True

    def _restore_port_hopping_on_startup() -> None:
        """Restore Hysteria2 iptables port-hopping rule after VPS/agent reboot (P5)."""
        with store.transaction() as state:
            if state.stack.hysteria2.enabled and state.stack.hysteria2.port_hopping:
                hop_active, msg = apply_hysteria2_port_hopping(state)
                state.stack.hysteria2.port_hopping_active = hop_active
                logger.info("Port hopping on startup: %s (%s)", hop_active, msg)

    enforced_allowed_snapshot: dict[str, tuple[str, ...]] | None = None
    # Last apply that could not be confirmed: the client snapshot it was for, the services still to
    # restart and the earliest moment to retry. None while running services match the saved config.
    enforce_pending: dict[str, Any] | None = None
    # Set when subscription files were pruned but NGINX did not reload. The files are already gone, so a
    # later call would find nothing to prune and report success without NGINX dropping the old locations.
    nginx_reload_pending = False

    def _compute_allowed_snapshot(state: AgentState) -> dict[str, tuple[str, ...]]:
        return {
            c.id: tuple(sorted(c.enabled_protocols))
            for c in state.clients
            if c.is_currently_allowed()
        }

    def _allowed_set_drifted(state: AgentState, current_snapshot: dict[str, tuple[str, ...]]) -> bool:
        """True when running client services may not match the saved config for the current client set."""
        if enforced_allowed_snapshot is None:
            return any(c.enabled and not c.is_currently_allowed() for c in state.clients)
        return current_snapshot != enforced_allowed_snapshot

    def _prune_subscriptions_and_reload(allowed_tokens: set[str]) -> tuple[list[str], bool]:
        """Drop subscription files of tokens that are no longer allowed and make NGINX pick that up."""
        nonlocal nginx_reload_pending
        pruned = gateway_driver.prune_subscriptions(allowed_tokens)
        if not pruned and not nginx_reload_pending:
            return [], True
        ok, err = _reload_nginx()
        nginx_reload_pending = not ok
        if not ok:
            logger.warning("NGINX не перечитал конфигурацию после очистки подписок: %s", err)
        return pruned, ok

    def _enforce_client_limits_once() -> dict[str, Any]:
        """Autonomously enforce client expiry & traffic quotas even while Mac is offline (C-1)."""
        nonlocal enforced_allowed_snapshot, enforce_pending
        with store.transaction(save=False) as state:
            if not state.clients:
                enforced_allowed_snapshot = {}
                enforce_pending = None
                return {
                    "changed": False,
                    "applied": True,
                    "active": 0,
                    "restarted": [],
                    "failed_services": [],
                    "pruned_subscriptions": 0,
                }

            stats_changed = False
            docker_ok = docker.is_available()
            if docker_ok:
                _, stats_changed = collect_and_accumulate_stats(state, docker)

            current_snapshot = _compute_allowed_snapshot(state)
            pending = enforce_pending
            needs_apply = _allowed_set_drifted(state, current_snapshot) or pending is not None

            if not needs_apply:
                enforced_allowed_snapshot = current_snapshot
                enforce_pending = None
                if stats_changed:
                    store.save(state)
                return {
                    "changed": False,
                    "applied": True,
                    "active": len(current_snapshot),
                    "restarted": [],
                    "failed_services": [],
                    "pruned_subscriptions": 0,
                }

            # Same client set as the unconfirmed apply: wait out the cooldown, then retry only what failed.
            # Without Docker nothing can be confirmed, so keep re-rendering and retry every cycle.
            retry_only: list[str] | None = None
            if docker_ok and pending is not None and pending["snapshot"] == current_snapshot:
                wait = pending["retry_not_before"] - time.monotonic()
                if wait > 0:
                    if stats_changed:
                        store.save(state)
                    logger.info(
                        "Автономный контроль лимитов: применение не подтверждено, повтор через %d с (ожидают: %s)",
                        int(wait),
                        pending["failed_services"],
                    )
                    return {
                        "changed": False,
                        "applied": False,
                        "cooldown": True,
                        "retry_in_seconds": int(wait),
                        "active": len(current_snapshot),
                        "restarted": [],
                        "failed_services": list(pending["failed_services"]),
                        "pruned_subscriptions": 0,
                    }
                retry_only = list(pending["failed_services"])

            store.save(state)
            for drv in (drivers["xray"], drivers["hysteria2"], drivers["amneziawg"]):
                if drv.is_enabled(state):
                    drv.render_configs(state)

            allowed_tokens = {c.sub_token for c in state.clients if c.is_currently_allowed()}
            pruned_subs, nginx_ok = _prune_subscriptions_and_reload(allowed_tokens)

            restarted, failed_services, _missing, service_results, services_applied = (
                _restart_client_services(
                    state,
                    restart_services=True,
                    only=retry_only,
                )
            )
            applied = services_applied and nginx_ok
            if applied:
                enforced_allowed_snapshot = current_snapshot
                enforce_pending = None
            else:
                if docker_ok:
                    enforce_pending = {
                        "snapshot": current_snapshot,
                        "failed_services": list(failed_services),
                        "retry_not_before": time.monotonic() + ENFORCE_RETRY_COOLDOWN_SECONDS,
                    }
                    retry_note = f"повтор через {int(ENFORCE_RETRY_COOLDOWN_SECONDS)} с"
                else:
                    retry_note = "повтор в следующем цикле"
                logger.warning(
                    "Автономный контроль лимитов не подтвердил применение: failed=%s nginx_ok=%s — %s",
                    failed_services,
                    nginx_ok,
                    retry_note,
                )
            logger.info(
                "Автономный контроль лимитов: active=%d, pruned_subs=%d, restarted=%s, applied=%s",
                len(current_snapshot),
                pruned_subs,
                restarted,
                applied,
            )
            return {
                "changed": True,
                "applied": applied,
                "services_applied": services_applied,
                "failed_services": failed_services,
                "service_results": service_results,
                "active": len(current_snapshot),
                "restarted": restarted,
                "pruned_subscriptions": pruned_subs,
            }

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(_restore_port_hopping_on_startup)

        async def _tls_renew_loop() -> None:
            while True:
                try:
                    await asyncio.sleep(86400)
                    await asyncio.to_thread(_maybe_auto_renew_tls)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.warning("Ошибка фонового цикла продления TLS: %s", exc)

        async def _client_limits_loop() -> None:
            while True:
                try:
                    await asyncio.sleep(60)
                    await asyncio.to_thread(_enforce_client_limits_once)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.warning("Ошибка фонового цикла контроля лимитов клиентов: %s", exc)

        renew_task = asyncio.create_task(_tls_renew_loop())
        limits_task = asyncio.create_task(_client_limits_loop())
        try:
            yield
        finally:
            for task in (renew_task, limits_task):
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(title="GutPanel Remote Agent", version=cfg.agent_version, lifespan=lifespan)
    app.state.store = store
    app.state.docker = docker
    app.state.drivers = drivers
    app.state.maybe_auto_renew_tls = _maybe_auto_renew_tls
    app.state.enforce_client_limits_once = _enforce_client_limits_once

    @app.middleware("http")
    async def verify_agent_token_middleware(request: Request, call_next: Any) -> Any:
        if request.url.path == "/api/health" and request.method == "GET":
            return await call_next(request)
        if cfg.allow_unauthenticated:
            return await call_next(request)
        expected_token = cfg.resolve_api_token()
        if not expected_token:
            return JSONResponse(
                status_code=503,
                content={"detail": "Токен доступа vps-agent не настроен или недоступен для чтения"},
            )
        auth_header = request.headers.get("authorization") or ""
        provided = ""
        if auth_header.lower().startswith("bearer "):
            provided = auth_header[7:].strip()
        elif request.headers.get("x-agent-token"):
            provided = request.headers.get("x-agent-token", "").strip()
        if not provided or not hmac.compare_digest(
            provided.encode("utf-8"), expected_token.encode("utf-8")
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Требуется корректный токен доступа vps-agent"},
            )
        return await call_next(request)

    # Prime psutil CPU baseline and enforce a >=2s window so 50ms KVM steal slices never show fake 100% spikes
    psutil.cpu_percent(interval=None)
    cpu_cache: dict[str, float] = {"ts": time.monotonic(), "val": 0.0}

    def _sample_cpu_percent() -> float:
        now = time.monotonic()
        if (now - cpu_cache["ts"]) >= 2.0:
            cpu_cache["val"] = round(float(psutil.cpu_percent(interval=None)), 1)
            cpu_cache["ts"] = now
        return cpu_cache["val"]

    def _collect_metrics() -> dict[str, Any]:
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage(str(cfg.data_dir if cfg.data_dir.exists() else "/"))
        net = psutil.net_io_counters()
        load_avg = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
        return {
            "cpu_percent": _sample_cpu_percent(),
            "cpu_count": psutil.cpu_count(logical=True) or 1,
            "load_avg": [round(x, 2) for x in load_avg],
            "memory": {
                "total_bytes": mem.total,
                "used_bytes": mem.used,
                "percent": mem.percent,
            },
            "disk": {
                "total_bytes": disk.total,
                "used_bytes": disk.used,
                "free_bytes": disk.free,
                "percent": disk.percent,
            },
            "network": {
                "bytes_sent": net.bytes_sent if net else 0,
                "bytes_recv": net.bytes_recv if net else 0,
            },
            "uptime_seconds": int(time.time() - psutil.boot_time()),
        }

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "vpspanel-agent",
            "version": cfg.agent_version,
            "uptime_seconds": int(time.monotonic() - started_at),
            "docker_available": docker.is_available(),
            "data_dir": str(cfg.data_dir),
            "host_data_dir": str(cfg.host_data_dir),
        }

    @app.get("/api/ready")
    def ready() -> dict[str, Any]:
        state = store.load()
        services = []
        for drv in drivers.values():
            item = drv.status(state)
            services.append(
                {
                    "name": item.name,
                    "enabled": item.enabled,
                    "running": item.running,
                    "state": item.state,
                }
            )
        docker_ok = docker.is_available()
        enabled_running = all(item["running"] for item in services if item["enabled"])
        return {
            "status": "ok" if docker_ok and enabled_running else "not_ready",
            "docker_available": docker_ok,
            "services": services,
        }

    @app.get("/api/system/metrics")
    def system_metrics() -> dict[str, Any]:
        return _collect_metrics()

    @app.get("/api/stack/config", response_model=StackConfig)
    def get_stack_config() -> StackConfig:
        stack = store.load().stack
        dom = stack.gateway.domain.strip()
        has_le = bool(dom and has_letsencrypt_cert(cfg.data_dir, dom))
        stack.gateway.self_steal_active = bool(stack.gateway.self_steal and has_le)
        return stack

    def _merge_stack_config(current: StackConfig, patch: dict[str, Any]) -> StackConfig:
        merged = current.model_dump()
        for section, value in patch.items():
            if section in merged and isinstance(merged[section], dict) and isinstance(value, dict):
                merged[section] = {**merged[section], **value}
            else:
                merged[section] = value
        return StackConfig.model_validate(merged)

    @app.put("/api/stack/config", response_model=StackConfig)
    def update_stack_config(payload: dict[str, Any]) -> StackConfig:
        with store.transaction() as state:
            try:
                state.stack = _merge_stack_config(state.stack, payload)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=exc.errors()) from exc
            if state.stack.amneziawg.enabled:
                ensure_awg_keys(state)
            hop_active, _ = apply_hysteria2_port_hopping(state)
            state.stack.hysteria2.port_hopping_active = hop_active
            for drv in drivers.values():
                if drv.is_enabled(state):
                    drv.render_configs(state)
            return state.stack

    @app.post("/api/stack/deploy")
    def deploy_stack() -> dict[str, Any]:
        if not docker.is_available():
            raise HTTPException(status_code=503, detail="Docker daemon недоступен")
        try:
            with store.transaction() as state:
                if state.stack.xray.path.strip() in {"", "/xhttp"}:
                    state.stack.xray.path = f"/api/v2/sync-{secrets.token_hex(4)}"
                if state.stack.xray.enabled:
                    ensure_reality_keys(state, docker)
                if state.stack.amneziawg.enabled:
                    ensure_awg_keys(state)
                cert_cn = state.stack.gateway.domain.strip() or state.stack.hysteria2.sni or "bing.com"
                cert_path, _ = ensure_selfsigned_cert(cfg.data_dir, common_name=cert_cn)
                dom = state.stack.gateway.domain.strip()
                has_le = bool(dom and has_letsencrypt_cert(cfg.data_dir, dom))
                if has_le:
                    state.stack.hysteria2.insecure = False
                    state.stack.hysteria2.pin_sha256 = ""
                else:
                    pin = get_cert_pin_sha256(cert_path)
                    if pin:
                        state.stack.hysteria2.pin_sha256 = pin
                for drv in drivers.values():
                    if drv.is_enabled(state):
                        drv.render_configs(state)
                compose_path = render_docker_compose(state, cfg.data_dir, cfg.host_data_dir)
                ok, output = deploy_compose_stack(compose_path, docker)
                hop_active, _ = apply_hysteria2_port_hopping(state)
                state.stack.hysteria2.port_hopping_active = hop_active
                docker.invalidate_cache()
                services_dump = [drv.status(state).model_dump() for drv in drivers.values()]
                doctor_dump = run_doctor_checks(
                    cfg.data_dir, docker, list(drivers.values()), state
                ).model_dump()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        if not ok:
            raise HTTPException(status_code=500, detail=output)

        return {
            "ok": True,
            "message": "Стек Stage 1 развёрнут и запущен",
            "output": output,
            "services": services_dump,
            "doctor": doctor_dump,
        }

    @app.get("/api/services", response_model=list[DriverStatus])
    def list_services() -> list[DriverStatus]:
        state = store.load()
        return [drv.status(state) for drv in drivers.values()]

    @app.post("/api/services/{service_name}/action")
    def service_action(service_name: str, payload: ServiceActionRequest) -> dict[str, Any]:
        drv = drivers.get(service_name)
        if not drv:
            raise HTTPException(status_code=404, detail=f"Сервис '{service_name}' не найден")
        with store._lock:
            state = store.load()
            ok, message = drv.perform_action(payload.action, state)
        if not ok:
            raise HTTPException(status_code=500, detail=message)
        return {"ok": True, "service": service_name, "action": payload.action, "message": message}

    @app.post("/api/tls/issue")
    def issue_tls(payload: IssueTlsRequest) -> dict[str, Any]:
        if not docker.is_available():
            raise HTTPException(status_code=503, detail="Docker daemon недоступен")
        try:
            domain = validate_domain(payload.domain)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with store.transaction() as state:
            state.stack.gateway.domain = domain
            state.stack.gateway.certbot_email = payload.email.strip()
            state.stack.hysteria2.sni = domain
            # Ensure nginx is running with webroot mounted on :80 first
            ensure_selfsigned_cert(cfg.data_dir, common_name=domain)
            for drv in drivers.values():
                if drv.is_enabled(state):
                    drv.render_configs(state)
            compose_path = render_docker_compose(state, cfg.data_dir, cfg.host_data_dir)
            ok_pre, msg_pre = deploy_compose_stack(compose_path, docker)
            if not ok_pre:
                raise HTTPException(status_code=500, detail=f"Не удалось подготовить NGINX: {msg_pre}")

            ok_cert, msg_cert = ensure_letsencrypt_cert(
                domain=domain,
                email=payload.email,
                data_dir=cfg.data_dir,
                host_data_dir=cfg.host_data_dir,
                docker=docker,
            )
            if not ok_cert:
                raise HTTPException(status_code=500, detail=msg_cert)

            state.stack.hysteria2.insecure = False
            state.stack.hysteria2.pin_sha256 = ""
            state.stack.gateway.self_steal = True
            state.stack.gateway.reality_sni = domain
            state.stack.gateway.xhttp_sni = domain
            state.stack.xray.reality_sni = domain
            state.stack.xray.xhttp_sni = domain
            for drv in drivers.values():
                if drv.is_enabled(state):
                    drv.render_configs(state)
            compose_path = render_docker_compose(state, cfg.data_dir, cfg.host_data_dir)
            ok_post, msg_post = deploy_compose_stack(compose_path, docker)
            if not ok_post:
                raise HTTPException(status_code=500, detail=f"Сертификат выдан, но рестарт стека не удался: {msg_post}")

        return {
            "ok": True,
            "domain": domain,
            "tls_valid": True,
            "expires_in_days": get_letsencrypt_cert_expiry_days(cfg.data_dir, domain),
            "message": f"Let's Encrypt TLS для {domain} выпущен и применён к NGINX и Hysteria2",
            "certbot_output": msg_cert,
        }

    @app.post("/api/tls/unified")
    def issue_unified_tls(payload: IssueUnifiedTlsRequest) -> dict[str, Any]:
        """Issue Let's Encrypt for the unified subscription domain only.

        /api/tls/issue replaces the node's domain and SNI and redeploys the stack.
        This route must not do that: the public subscription name is an extra NGINX
        server, and the node's own certificate stays as it is.
        """
        if not docker.is_available():
            raise HTTPException(status_code=503, detail="Docker daemon недоступен")
        try:
            domain = validate_domain(payload.domain)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with store.transaction() as state:
            gw = state.stack.gateway
            own = gw.domain.strip().lower().rstrip(".")
            if domain == own:
                if has_letsencrypt_cert(cfg.data_dir, domain):
                    return {
                        "ok": True,
                        "domain": domain,
                        "tls_valid": True,
                        "already": True,
                        "expires_in_days": get_letsencrypt_cert_expiry_days(cfg.data_dir, domain),
                        "message": f"Домен {domain} уже покрыт сертификатом этого сервера",
                    }
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Единый домен совпадает с доменом сервера. "
                        "Выпустите SSL в карточке этого сервера."
                    ),
                )
            if gw.unified_decoy_domain.strip().lower() != domain:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Сначала сохраните этот домен как единый, "
                        "чтобы сервер ответил на проверку Let's Encrypt"
                    ),
                )

            email = payload.email.strip() or gw.certbot_email.strip()
            ok_cert, msg_cert = ensure_letsencrypt_cert(
                domain=domain,
                email=email,
                data_dir=cfg.data_dir,
                host_data_dir=cfg.host_data_dir,
                docker=docker,
            )
            if not ok_cert:
                raise HTTPException(status_code=500, detail=msg_cert)

            nginx_path = cfg.data_dir / "gateway" / "nginx.conf"
            previous_nginx = (
                nginx_path.read_text(encoding="utf-8") if nginx_path.is_file() else None
            )
            gateway_driver.render_configs(state)
            if drivers["gateway"].status(state).state != "missing":
                ok_nginx, err_nginx = _apply_nginx_config()
                if not ok_nginx:
                    if previous_nginx is not None:
                        nginx_path.write_text(previous_nginx, encoding="utf-8")
                    raise HTTPException(
                        status_code=500,
                        detail=f"Сертификат выпущен, но NGINX не принял конфигурацию: {err_nginx}",
                    )

        return {
            "ok": True,
            "domain": domain,
            "tls_valid": has_letsencrypt_cert(cfg.data_dir, domain),
            "already": False,
            "expires_in_days": get_letsencrypt_cert_expiry_days(cfg.data_dir, domain),
            "message": f"Let's Encrypt TLS для единого домена {domain} выпущен и применён к NGINX",
        }

    @app.get("/api/tls/unified")
    def unified_tls_status() -> dict[str, Any]:
        state = store.load()
        domain = state.stack.gateway.unified_decoy_domain.strip().lower()
        valid = bool(domain) and has_letsencrypt_cert(cfg.data_dir, domain)
        return {
            "domain": domain,
            "tls_valid": valid,
            "expires_in_days": get_letsencrypt_cert_expiry_days(cfg.data_dir, domain) if valid else None,
        }

    @app.post("/api/tls/renew")
    def renew_tls() -> dict[str, Any]:
        if not docker.is_available():
            raise HTTPException(status_code=503, detail="Docker daemon недоступен")
        state = store.load()
        domain = state.stack.gateway.domain.strip()
        ok_renew, msg_renew = renew_letsencrypt_certs(
            data_dir=cfg.data_dir,
            host_data_dir=cfg.host_data_dir,
            docker=docker,
        )
        if not ok_renew:
            raise HTTPException(status_code=500, detail=msg_renew)
        ok_nginx, err_nginx = _reload_nginx()
        ok_hy2 = True
        err_hy2 = ""
        if state.stack.hysteria2.enabled:
            ok_hy2, err_hy2 = docker.action("vpspanel-hysteria2", "restart")
        services_applied = ok_nginx and ok_hy2
        warnings: list[str] = []
        if not ok_nginx:
            warnings.append(f"NGINX reload: {err_nginx}")
        if not ok_hy2:
            warnings.append(f"Hysteria2 restart: {err_hy2}")
        return {
            "ok": services_applied,
            "renewed": True,
            "services_applied": services_applied,
            "nginx_reloaded": ok_nginx,
            "hysteria2_restarted": ok_hy2,
            "warnings": warnings,
            "domain": domain,
            "expires_in_days": get_letsencrypt_cert_expiry_days(cfg.data_dir, domain) if domain else None,
            "message": (
                "Проверка и продление сертификатов Let's Encrypt выполнены и применены"
                if services_applied
                else f"Сертификат продлён, но не все сервисы применили его: {'; '.join(warnings)}"
            ),
            "certbot_output": msg_renew,
        }

    @app.post("/api/subscriptions/publish")
    def publish_subscription(payload: PublishSubscriptionRequest) -> dict[str, Any]:
        try:
            path = gateway_driver.publish_subscription(
                sub_token=payload.sub_token,
                base64_payload=payload.base64_payload,
                userinfo_header=payload.userinfo_header,
                profile_title=payload.profile_title,
                routing_b64=payload.routing_b64,
                max_devices=payload.max_devices,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reloaded = True
        reload_error = ""
        if payload.reload_nginx:
            reloaded, reload_error = _reload_nginx()
        return {
            "published": True,
            "applied": reloaded,
            "reloaded": reloaded,
            "reload_error": "" if reloaded else reload_error,
            "path": str(path),
        }

    @app.post("/api/subscriptions/publish-batch")
    def publish_subscriptions_batch(
        payload: PublishSubscriptionBatchRequest,
    ) -> dict[str, Any]:
        written = 0
        errors: list[str] = []
        for item in payload.items:
            try:
                gateway_driver.publish_subscription(
                    sub_token=item.sub_token,
                    base64_payload=item.base64_payload,
                    userinfo_header=item.userinfo_header,
                    profile_title=item.profile_title,
                    routing_b64=item.routing_b64,
                    max_devices=item.max_devices,
                )
                written += 1
            except ValueError as exc:
                errors.append(f"{item.sub_token}: {exc}")
        reloaded = True
        reload_error = ""
        if payload.reload_nginx and written > 0:
            reloaded, reload_error = _reload_nginx()
        applied = written if (written == 0 or reloaded) else 0
        return {
            "expected": len(payload.items),
            "written": written,
            "applied": applied,
            "reloaded": reloaded,
            "reload_error": "" if reloaded else reload_error,
            "errors": errors,
        }

    @app.get("/api/clients", response_model=list[ClientRecord])
    def list_clients() -> list[ClientRecord]:
        return store.load().clients

    @app.get("/api/clients/stats", response_model=list[ClientLiveStat])
    def get_clients_stats() -> list[ClientLiveStat]:
        with store.transaction(save=False) as state:
            stats, changed = collect_and_accumulate_stats(state, docker)
            if changed:
                store.save(state)
            return stats

    @app.post("/api/clients/sync")
    def sync_clients(payload: SyncClientsRequest) -> dict[str, Any]:
        for incoming in payload.clients:
            if not SAFE_CLIENT_NAME_RE.match(incoming.name.strip()):
                raise HTTPException(
                    status_code=400,
                    detail=f"Недопустимое имя клиента '{incoming.name}': запрещены '@', переносы строк и спецсимволы",
                )
        with store.transaction() as state:
            incoming_revision = payload.revision
            if (
                incoming_revision is not None
                and incoming_revision < state.accepted_client_revision
            ):
                return {
                    "synced": len(state.clients),
                    "active": sum(1 for c in state.clients if c.is_currently_allowed()),
                    "saved": False,
                    "stale": True,
                    "applied": False,
                    "applied_revision": state.applied_client_revision,
                    "accepted_revision": state.accepted_client_revision,
                    "services_applied": False,
                    "nginx_reloaded": True,
                    "restart_requested": bool(payload.restart_services),
                    "restart_forced_by_limits": False,
                    "restarted": [],
                    "failed_services": [],
                    "missing_services": [],
                    "service_results": {},
                    "pruned_subscriptions": [],
                    "warnings": ["Запрос старше уже принятой ревизии клиентов и не записан"],
                }
            prev_by_id = {c.id: c for c in state.clients}
            merged: list[ClientRecord] = []
            for incoming in payload.clients:
                incoming.name = incoming.name.strip()
                prev = prev_by_id.get(incoming.id)
                if prev:
                    if incoming.traffic_reset_epoch > prev.traffic_reset_epoch:
                        # Explicit traffic reset from control plane: keep incoming counters as-is
                        pass
                    elif incoming.traffic_reset_epoch < prev.traffic_reset_epoch:
                        incoming.traffic_reset_epoch = prev.traffic_reset_epoch
                        incoming.traffic_up_bytes = prev.traffic_up_bytes
                        incoming.traffic_down_bytes = prev.traffic_down_bytes
                    else:
                        incoming.traffic_up_bytes = max(incoming.traffic_up_bytes, prev.traffic_up_bytes)
                        incoming.traffic_down_bytes = max(
                            incoming.traffic_down_bytes, prev.traffic_down_bytes
                        )
                    if not incoming.last_seen_at:
                        incoming.last_seen_at = prev.last_seen_at
                    if not incoming.awg_private_key and prev.awg_private_key:
                        incoming.awg_private_key = prev.awg_private_key
                    if not incoming.awg_public_key and prev.awg_public_key:
                        incoming.awg_public_key = prev.awg_public_key
                    if not incoming.awg_ip and prev.awg_ip:
                        incoming.awg_ip = prev.awg_ip
                    incoming.awg_last_rx_bytes = prev.awg_last_rx_bytes
                    incoming.awg_last_tx_bytes = prev.awg_last_tx_bytes
                merged.append(incoming)
            state.clients = merged
            if state.stack.amneziawg.enabled:
                ensure_awg_keys(state)
            for drv in (drivers["xray"], drivers["hysteria2"], drivers["amneziawg"]):
                if drv.is_enabled(state):
                    drv.render_configs(state)

            allowed_tokens = {c.sub_token for c in state.clients if c.is_currently_allowed()}
            pruned_subs, nginx_reloaded = _prune_subscriptions_and_reload(allowed_tokens)

            # "No restart" is only honoured while the running services are known to match the saved
            # config. If the set of allowed clients differs from what was applied last (e.g. a client
            # expired seconds after the panel computed its state), limits must be enforced right here.
            current_snapshot = _compute_allowed_snapshot(state)
            restart_forced_by_limits = not payload.restart_services and _allowed_set_drifted(
                state, current_snapshot
            )
            restarted, failed_services, missing_services, service_results, services_applied = (
                _restart_client_services(
                    state,
                    restart_services=payload.restart_services or restart_forced_by_limits,
                )
            )
            applied = services_applied and nginx_reloaded
            if incoming_revision is not None:
                state.accepted_client_revision = incoming_revision
                if applied:
                    state.applied_client_revision = incoming_revision

            nonlocal enforced_allowed_snapshot, enforce_pending
            if applied:
                enforced_allowed_snapshot = current_snapshot
                enforce_pending = None
            elif docker.is_available():
                # The enforcement loop retries what failed here, but not before the cooldown.
                enforce_pending = {
                    "snapshot": current_snapshot,
                    "failed_services": list(failed_services),
                    "retry_not_before": time.monotonic() + ENFORCE_RETRY_COOLDOWN_SECONDS,
                }
            warnings = [
                f"Сервис {drivers[name].title} включён, но его контейнер отсутствует: "
                "конфиг сохранён, перезапуск невозможен"
                for name in missing_services
            ]
            return {
                "synced": len(state.clients),
                "active": sum(1 for c in state.clients if c.is_currently_allowed()),
                "saved": True,
                "stale": False,
                "applied": applied,
                "applied_revision": state.applied_client_revision,
                "accepted_revision": state.accepted_client_revision,
                "services_applied": services_applied,
                "nginx_reloaded": nginx_reloaded,
                "restart_requested": bool(payload.restart_services),
                "restart_forced_by_limits": restart_forced_by_limits,
                "restarted": restarted,
                "failed_services": failed_services,
                "missing_services": missing_services,
                "service_results": service_results,
                "pruned_subscriptions": pruned_subs,
                "warnings": warnings,
            }

    @app.post("/api/clients", response_model=ClientRecord, status_code=201)
    def create_client(payload: ClientCreateRequest) -> ClientRecord:
        clean_name = payload.name.strip()
        if not SAFE_CLIENT_NAME_RE.match(clean_name):
            raise HTTPException(
                status_code=400,
                detail="Недопустимое имя клиента: запрещены '@', переносы строк и спецсимволы",
            )
        with store.transaction() as state:
            if any(c.name.lower() == clean_name.lower() for c in state.clients):
                raise HTTPException(status_code=409, detail=f"Клиент '{clean_name}' уже существует")
            client = ClientRecord(
                name=clean_name,
                expires_at=payload.expires_at,
                traffic_limit_bytes=payload.traffic_limit_bytes,
                notes=payload.notes.strip(),
            )
            state.clients.append(client)
            for drv in (drivers["xray"], drivers["hysteria2"]):
                if drv.is_enabled(state):
                    drv.render_configs(state)
            return client

    @app.delete("/api/clients/{client_id}")
    def delete_client(client_id: str) -> dict[str, bool]:
        with store.transaction() as state:
            removed_client = next((c for c in state.clients if c.id == client_id), None)
            if not removed_client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            state.clients = [c for c in state.clients if c.id != client_id]
            if gateway_driver.revoke_subscription(removed_client.sub_token) and docker.is_available():
                docker._run(["exec", "vpspanel-gateway-nginx", "nginx", "-s", "reload"], timeout=5)
            for drv in (drivers["xray"], drivers["hysteria2"], drivers["amneziawg"]):
                if drv.is_enabled(state):
                    drv.render_configs(state)
            return {"deleted": True}

    @app.get("/api/clients/{client_id}/amneziawg")
    def get_client_amneziawg(
        client_id: str,
        endpoint: str = Query(..., min_length=1, max_length=255),
    ) -> dict[str, Any]:
        clean_endpoint = endpoint.strip()
        if not SAFE_HOSTNAME_RE.match(clean_endpoint):
            raise HTTPException(
                status_code=400,
                detail="Недопустимый endpoint для AmneziaWG: разрешены только хост/IP без пробелов и спецсимволов",
            )
        with store.transaction(save=False) as state:
            client = next((c for c in state.clients if c.id == client_id), None)
            if not client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            keys_changed = ensure_awg_keys(state)
            if keys_changed:
                store.save(state)
            awg_path = awg_driver.primary_config_path()
            # Never restart the shared AmneziaWG container on a read/download GET request.
            needs_apply = bool(
                state.stack.amneziawg.enabled
                and (
                    keys_changed
                    or not awg_path.is_file()
                    or client.awg_public_key not in awg_path.read_text(encoding="utf-8", errors="ignore")
                )
            )
            conf_text = awg_driver.render_client_conf(state, client, clean_endpoint)
            return {
                "client_name": client.name,
                "awg_ip": client.awg_ip,
                "filename": f"{client.name}-amneziawg.conf",
                "conf": conf_text,
                "enabled": state.stack.amneziawg.enabled,
                "needs_apply": needs_apply,
            }

    @app.post("/api/services/{service_name}/toggle")
    def toggle_service(service_name: str, payload: ToggleServiceRequest) -> dict[str, Any]:
        if service_name not in {"amneziawg", "warp", "https_proxy", "adguard"}:
            raise HTTPException(
                status_code=400,
                detail="Переключение поддерживается для amneziawg, warp, adguard и https_proxy",
            )
        with store.transaction() as state:
            if service_name == "https_proxy":
                state.stack.xray.enable_https_proxy = payload.enabled
            else:
                getattr(state.stack, service_name).enabled = payload.enabled
                if service_name == "amneziawg" and payload.enabled:
                    ensure_awg_keys(state)
            for drv in drivers.values():
                if drv.is_enabled(state):
                    drv.render_configs(state)
            return {"ok": True, "service": service_name, "enabled": payload.enabled}

    @app.get("/api/decoy/presets")
    def list_decoy_presets() -> dict[str, Any]:
        state = store.load()
        gw = state.stack.gateway
        return {
            "presets": DECOY_PRESETS,
            "current_template": gw.decoy_template,
            "resolved_template": resolve_decoy_template(gw.decoy_template, domain=gw.domain),
            "has_custom_html": bool(gw.custom_decoy_html.strip()),
        }

    @app.post("/api/decoy/apply")
    def apply_decoy(payload: DecoyApplyRequest) -> dict[str, Any]:
        if payload.template == "custom" and not payload.custom_html.strip():
            raise HTTPException(
                status_code=400,
                detail="Для шаблона 'custom' необходимо передать HTML-код страницы",
            )
        with store.transaction() as state:
            prev_template = state.stack.gateway.decoy_template
            prev_html = state.stack.gateway.custom_decoy_html
            state.stack.gateway.decoy_template = payload.template
            if payload.template == "custom":
                state.stack.gateway.custom_decoy_html = payload.custom_html
            gateway_driver.render_configs(state)
            if docker.is_available():
                ok_nginx, err_nginx = _reload_nginx()
                if not ok_nginx:
                    state.stack.gateway.decoy_template = prev_template
                    state.stack.gateway.custom_decoy_html = prev_html
                    gateway_driver.render_configs(state)
                    raise HTTPException(
                        status_code=500,
                        detail=f"NGINX не принял заглушку: {err_nginx}",
                    )
            resolved = resolve_decoy_template(
                state.stack.gateway.decoy_template,
                domain=state.stack.gateway.domain,
            )
            return {
                "ok": True,
                "template": state.stack.gateway.decoy_template,
                "resolved_template": resolved,
                "message": f"Сайт-заглушка обновлён ({resolved})",
            }

    @app.get("/api/decoy/export")
    def export_decoy() -> dict[str, Any]:
        """Return the effective decoy of this server so another host/domain can repeat it."""
        gw = store.load().stack.gateway
        resolved = resolve_decoy_template(gw.decoy_template, domain=gw.domain)
        is_custom = gw.decoy_template == "custom" and bool(gw.custom_decoy_html.strip())
        return {
            "template": gw.decoy_template,
            "resolved_template": resolved,
            "is_custom": is_custom,
            "custom_html": gw.custom_decoy_html if is_custom else "",
            "unified": {
                "domain": gw.unified_decoy_domain,
                "template": gw.unified_decoy_template,
                "has_custom_html": bool(gw.unified_decoy_custom_html.strip()),
            },
        }

    @app.post("/api/decoy/unified")
    def apply_unified_decoy(payload: DecoyUnifiedRequest) -> dict[str, Any]:
        domain_raw = payload.domain.strip().lower().rstrip(".")
        if domain_raw:
            try:
                domain_clean = validate_domain(domain_raw)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            domain_clean = ""
        if domain_clean and payload.template == "custom" and not payload.custom_html.strip():
            raise HTTPException(
                status_code=400,
                detail="Для шаблона 'custom' необходимо передать HTML-код страницы",
            )

        with store.transaction() as state:
            gw = state.stack.gateway
            if domain_clean and domain_clean == gw.domain.strip():
                # Unified domain equals this server's own domain: it already serves this server's decoy.
                prev_domain = gw.unified_decoy_domain
                gw.unified_decoy_domain = ""
                gw.unified_decoy_custom_html = ""
                changed = bool(prev_domain)
                if changed:
                    gateway_driver.render_configs(state)
                    if docker.is_available():
                        docker._run(["exec", "vpspanel-gateway-nginx", "nginx", "-s", "reload"], timeout=5)
                return {
                    "ok": True,
                    "changed": changed,
                    "active": False,
                    "domain": domain_clean,
                    "message": "Единый домен совпадает с доменом этого сервера — используется его заглушка",
                }

            new_template = payload.template if domain_clean else "random"
            new_html = payload.custom_html if (domain_clean and payload.template == "custom") else ""
            unchanged = (
                gw.unified_decoy_domain == domain_clean
                and gw.unified_decoy_template == new_template
                and gw.unified_decoy_custom_html == new_html
            )
            if unchanged:
                return {
                    "ok": True,
                    "changed": False,
                    "active": bool(domain_clean),
                    "domain": domain_clean,
                    "template": new_template,
                    "message": "Заглушка единого домена уже актуальна",
                }

            prev = (
                gw.unified_decoy_domain,
                gw.unified_decoy_template,
                gw.unified_decoy_custom_html,
            )
            gw.unified_decoy_domain = domain_clean
            gw.unified_decoy_template = new_template  # type: ignore[assignment]
            gw.unified_decoy_custom_html = new_html
            gateway_driver.render_configs(state)

            if docker.is_available() and drivers["gateway"].status(state).state != "missing":
                ok_nginx, err_nginx = _reload_nginx()
                if not ok_nginx:
                    # Roll back in-memory state and on-disk files before reporting the failure.
                    gw.unified_decoy_domain, gw.unified_decoy_template, gw.unified_decoy_custom_html = prev  # type: ignore[assignment]
                    gateway_driver.render_configs(state)
                    raise HTTPException(
                        status_code=500,
                        detail=f"NGINX не принял конфигурацию заглушки единого домена: {err_nginx}",
                    )

            resolved = (
                resolve_decoy_template(new_template, domain=domain_clean) if domain_clean else ""
            )
            return {
                "ok": True,
                "changed": True,
                "active": bool(domain_clean),
                "domain": domain_clean,
                "template": new_template,
                "resolved_template": resolved,
                "message": (
                    f"Заглушка единого домена {domain_clean} применена ({resolved})"
                    if domain_clean
                    else "Заглушка единого домена отключена"
                ),
            }

    @app.post("/api/cascade/apply")
    def apply_cascade(payload: CascadeApplyConfig) -> dict[str, Any]:
        with store.transaction() as state:
            if payload.inbound_path and payload.inbound_tag:
                existing_idx = next(
                    (i for i, c in enumerate(state.stack.cascades) if c.cascade_id == payload.cascade_id),
                    None,
                )
                used_ports = {
                    c.inbound_port
                    for c in state.stack.cascades
                    if c.cascade_id != payload.cascade_id and c.inbound_port > 0
                }
                port = payload.inbound_port
                if existing_idx is not None and port <= 0:
                    prev_port = state.stack.cascades[existing_idx].inbound_port
                    if prev_port > 0 and prev_port not in used_ports:
                        port = prev_port
                if port <= 0 or port in used_ports:
                    port = next(p for p in range(10500, 10600) if p not in used_ports)
                entry = payload.model_copy(update={"enabled": True, "inbound_port": port})
                if existing_idx is not None:
                    state.stack.cascades[existing_idx] = entry
                else:
                    state.stack.cascades.append(entry)
                drivers["xray"].render_configs(state)
                drivers["gateway"].render_configs(state)
                nginx_reloaded, nginx_err = _reload_nginx()
                if not nginx_reloaded and docker.is_available() and drivers["gateway"].status(state).state != "missing":
                    raise HTTPException(status_code=500, detail=f"Ошибка reload NGINX для каскада: {nginx_err}")
                restarted = False
                if docker.is_available() and drivers["xray"].status(state).state != "missing":
                    ok, msg = docker.action(drivers["xray"].container_name, "restart")
                    if not ok:
                        raise HTTPException(status_code=500, detail=f"Ошибка перезапуска Xray: {msg}")
                    restarted = True
                return {
                    "ok": True,
                    "cascade_id": entry.cascade_id,
                    "cascade_name": entry.cascade_name,
                    "inbound_tag": entry.inbound_tag,
                    "inbound_path": entry.inbound_path,
                    "inbound_port": entry.inbound_port,
                    "active_cascades_count": sum(1 for c in state.stack.cascades if c.enabled),
                    "outbounds_count": len(entry.outbounds),
                    "rules_count": len(entry.routing_rules),
                    "restarted": restarted,
                    "nginx_reloaded": nginx_reloaded,
                    "message": f"Изолированный каскад «{entry.cascade_name}» применён ({entry.inbound_path})",
                }

            state.stack.cascade = payload.model_copy(update={"enabled": True})
            drivers["xray"].render_configs(state)
            restarted = False
            if docker.is_available() and drivers["xray"].status(state).state != "missing":
                ok, msg = docker.action(drivers["xray"].container_name, "restart")
                if not ok:
                    raise HTTPException(status_code=500, detail=f"Ошибка перезапуска Xray: {msg}")
                restarted = True
            return {
                "ok": True,
                "cascade_id": state.stack.cascade.cascade_id,
                "cascade_name": state.stack.cascade.cascade_name,
                "outbounds_count": len(state.stack.cascade.outbounds),
                "rules_count": len(state.stack.cascade.routing_rules),
                "restarted": restarted,
                "message": f"Каскад «{state.stack.cascade.cascade_name}» применён на Xray",
            }

    @app.post("/api/cascade/clear")
    def clear_cascade(cascade_id: str | None = None) -> dict[str, Any]:
        with store.transaction() as state:
            if cascade_id:
                state.stack.cascades = [
                    c for c in state.stack.cascades if c.cascade_id != cascade_id
                ]
                if state.stack.cascade.cascade_id == cascade_id:
                    state.stack.cascade = CascadeApplyConfig(enabled=False)
            else:
                state.stack.cascade = CascadeApplyConfig(enabled=False)
                state.stack.cascades = []
            drivers["xray"].render_configs(state)
            drivers["gateway"].render_configs(state)
            nginx_reloaded, _ = _reload_nginx()
            restarted = False
            if docker.is_available() and drivers["xray"].status(state).state != "missing":
                ok, msg = docker.action(drivers["xray"].container_name, "restart")
                if not ok:
                    raise HTTPException(status_code=500, detail=f"Ошибка перезапуска Xray: {msg}")
                restarted = True
            return {
                "ok": True,
                "restarted": restarted,
                "nginx_reloaded": nginx_reloaded,
                "active_cascades_count": sum(1 for c in state.stack.cascades if c.enabled),
                "message": (
                    f"Каскад {cascade_id} отключён"
                    if cascade_id
                    else "Каскад отключён, Xray работает в обычном прямом режиме"
                ),
            }

    @app.post("/api/tools/scan-sni", response_model=list[SniProbeResult])
    def tools_scan_sni(payload: ScanSniRequest) -> list[SniProbeResult]:
        return scan_sni_candidates(payload.extra_domains)

    @app.get("/api/tools/bbr")
    def tools_bbr() -> dict[str, Any]:
        return get_bbr_status()

    @app.post("/api/tools/stealth-tuning")
    def tools_stealth_tuning(payload: StealthTuningRequest) -> dict[str, Any]:
        with store.transaction() as state:
            awg_changed = False
            hy2_changed = False
            if payload.utls_fingerprint is not None:
                state.stack.xray.utls_fingerprint = payload.utls_fingerprint
            if payload.rotate_xhttp_path:
                state.stack.xray.path = f"/api/v2/sync-{secrets.token_hex(4)}"
            if payload.awg2_mimicry is not None:
                state.stack.amneziawg.awg2_mimicry = payload.awg2_mimicry
                awg_changed = True
            if payload.awg_protocol_version is not None:
                state.stack.amneziawg.protocol_version = payload.awg_protocol_version
                if state.stack.amneziawg.enabled:
                    ensure_awg_keys(state)
                awg_changed = True
            if payload.hysteria2_port_hopping is not None:
                try:
                    state.stack.hysteria2.port_hopping = type(state.stack.hysteria2).validate_port_hopping(
                        payload.hysteria2_port_hopping
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                hop_active, _ = apply_hysteria2_port_hopping(state)
                state.stack.hysteria2.port_hopping_active = hop_active
                hy2_changed = True
            if payload.block_bittorrent is not None:
                state.stack.xray.block_bittorrent = payload.block_bittorrent
            if payload.block_ru_traffic is not None:
                state.stack.xray.block_ru_traffic = payload.block_ru_traffic
                hy2_changed = True
            for drv in drivers.values():
                if drv.is_enabled(state):
                    drv.render_configs(state)
            if docker.is_available():
                docker._run(["exec", "vpspanel-gateway-nginx", "nginx", "-s", "reload"], timeout=5)
                if drivers["xray"].status(state).state != "missing":
                    docker.action(drivers["xray"].container_name, "restart")
                if awg_changed and drivers["amneziawg"].is_enabled(state) and drivers["amneziawg"].status(state).state != "missing":
                    docker.action(drivers["amneziawg"].container_name, "restart")
                if hy2_changed and drivers["hysteria2"].is_enabled(state) and drivers["hysteria2"].status(state).state != "missing":
                    docker.action(drivers["hysteria2"].container_name, "restart")
            return {
                "ok": True,
                "utls_fingerprint": state.stack.xray.utls_fingerprint,
                "xhttp_path": state.stack.xray.path,
                "awg2_mimicry": state.stack.amneziawg.awg2_mimicry,
                "awg_protocol_version": state.stack.amneziawg.protocol_version,
                "hysteria2_port_hopping": state.stack.hysteria2.port_hopping,
                "hysteria2_port_hopping_active": state.stack.hysteria2.port_hopping_active,
                "block_bittorrent": state.stack.xray.block_bittorrent,
                "block_ru_traffic": state.stack.xray.block_ru_traffic,
            }

    @app.get("/api/backup/archive")
    def backup_archive() -> Response:
        archive = create_backup_tar_gz(cfg.data_dir)
        return Response(
            content=archive,
            media_type="application/gzip",
            headers={"Content-Disposition": 'attachment; filename="vpspanel-data.tar.gz"'},
        )

    def _run_backup_restore_blocking(raw: bytes) -> dict[str, Any]:
        # One restore owns the node until the new stack is confirmed or the snapshot is put back.
        with store._lock:
            return _restore_holding_lock(raw)

    def _restore_holding_lock(raw: bytes) -> dict[str, Any]:
        nonlocal enforced_allowed_snapshot, enforce_pending
        op_id = secrets.token_hex(8)
        prev_snapshot = create_backup_tar_gz(cfg.data_dir)
        snapshot_path = cfg.data_dir / f".pre_restore_{op_id}.tar.gz"
        manifest_path = cfg.data_dir / f".pre_restore_{op_id}.json"
        cfg.data_dir.mkdir(parents=True, exist_ok=True)

        def _manifest(status: str, **extra: object) -> None:
            payload = {"op_id": op_id, "status": status, **extra}
            tmp = manifest_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, manifest_path)

        snapshot_tmp = snapshot_path.with_suffix(".tar.gz.tmp")
        snapshot_tmp.write_bytes(prev_snapshot)
        os.chmod(snapshot_tmp, 0o600)
        os.replace(snapshot_tmp, snapshot_path)
        _manifest("started")
        try:
            restored = restore_backup_tar_gz(cfg.data_dir, raw, require_state_json=True)
            state = store.load()
            ensure_selfsigned_cert(cfg.data_dir, common_name=state.stack.gateway.domain or "localhost")
            ensure_reality_keys(state, docker)
            ensure_awg_keys(state)
            store.save(state)
            for drv in drivers.values():
                if drv.is_enabled(state):
                    drv.render_configs(state)
            compose_path = render_docker_compose(state, cfg.data_dir, cfg.host_data_dir)
        except Exception as exc:
            rollback_error = ""
            try:
                if snapshot_path.is_file():
                    restore_backup_tar_gz(
                        cfg.data_dir,
                        snapshot_path.read_bytes(),
                        require_state_json=False,
                    )
                else:
                    rollback_error = "снимок для отката не найден"
            except Exception as rb_exc:
                rollback_error = str(rb_exc)
            if rollback_error:
                _manifest("rollback_failed", error=rollback_error)
                detail = (
                    f"Ошибка восстановления: {exc}. "
                    f"Откат не подтверждён: {rollback_error}. Снимок {snapshot_path.name} сохранён."
                )
            else:
                snapshot_path.unlink(missing_ok=True)
                manifest_path.unlink(missing_ok=True)
                detail = f"Ошибка восстановления: {exc}. Предыдущие файлы возвращены из снимка."
            raise HTTPException(status_code=400, detail=detail) from exc

        if not docker.is_available():
            # Keep this operation's snapshot on disk so the operator can still roll back manually.
            _manifest("files_restored", services_applied=False)
            return {
                "ok": True,
                "restore_id": op_id,
                "restored_files": restored,
                "services_applied": False,
                "snapshot_preserved": snapshot_path.is_file(),
                "running_services": [],
                "warning": "Docker недоступен: файлы и конфиги восстановлены, сервисы не перезапускались (снимок для отката сохранён)",
            }

        ok_deploy, deploy_msg = deploy_compose_stack(compose_path, docker)
        docker.invalidate_cache()
        enabled_statuses = [drv.status(state) for drv in drivers.values() if drv.is_enabled(state)]
        running_services = [st.name for st in enabled_statuses if st.running]
        not_running = [st.name for st in enabled_statuses if not st.running]
        if not ok_deploy or not_running:
            detail_parts = []
            if not ok_deploy:
                detail_parts.append(f"ошибка перезапуска стека: {deploy_msg}")
            if not_running:
                detail_parts.append(f"не запустились сервисы: {', '.join(not_running)}")
            rollback_ok = False
            rollback_note = "снимок для отката не найден"
            try:
                if snapshot_path.is_file():
                    restore_backup_tar_gz(
                        cfg.data_dir,
                        snapshot_path.read_bytes(),
                        require_state_json=False,
                    )
                    prev_state = store.load()
                    for drv in drivers.values():
                        if drv.is_enabled(prev_state):
                            drv.render_configs(prev_state)
                    prev_compose = render_docker_compose(prev_state, cfg.data_dir, cfg.host_data_dir)
                    ok_rb_deploy, rb_msg = deploy_compose_stack(prev_compose, docker)
                    docker.invalidate_cache()
                    rb_statuses = [
                        drv.status(prev_state) for drv in drivers.values() if drv.is_enabled(prev_state)
                    ]
                    rb_down = [st.name for st in rb_statuses if not st.running]
                    rollback_ok = ok_rb_deploy and not rb_down
                    if rollback_ok:
                        rollback_note = "предыдущая рабочая конфигурация автоматически восстановлена"
                        snapshot_path.unlink(missing_ok=True)
                        manifest_path.unlink(missing_ok=True)
                    else:
                        why = rb_msg if not ok_rb_deploy else f"не запустились: {', '.join(rb_down)}"
                        rollback_note = f"файлы откатаны, но сервисы не подтвердили запуск: {why}"
                        _manifest("rollback_failed", error=rollback_note)
            except Exception as rb_exc:
                rollback_note = f"автоматический откат не удался: {rb_exc}"
                _manifest("rollback_failed", error=rollback_note)
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Восстановление отменено — сервисы не подтвердили запуск ({'; '.join(detail_parts)}). "
                    f"Статус отката ({'ok' if rollback_ok else 'failed'}): {rollback_note}"
                ),
            )

        snapshot_path.unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
        # The stack was force-recreated from the restored configs: this client set is what runs now.
        enforced_allowed_snapshot = _compute_allowed_snapshot(state)
        enforce_pending = None
        return {
            "ok": True,
            "restore_id": op_id,
            "restored_files": restored,
            "services_applied": True,
            "rollback_applied": False,
            "running_services": running_services,
            "deploy_message": deploy_msg,
        }

    @app.post("/api/backup/restore")
    async def backup_restore(request: Request) -> dict[str, Any]:
        raw = await request.body()
        if not raw:
            raise HTTPException(status_code=400, detail="Пустой архив бэкапа")
        if len(raw) > MAX_BACKUP_ARCHIVE_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Архив бэкапа превышает допустимый размер ({MAX_BACKUP_ARCHIVE_BYTES // (1024 * 1024)} МБ)",
            )
        return await asyncio.to_thread(_run_backup_restore_blocking, raw)

    @app.get("/api/doctor", response_model=DoctorReport)
    def doctor() -> DoctorReport:
        state = store.load()
        return run_doctor_checks(cfg.data_dir, docker, list(drivers.values()), state)

    @app.get("/api/snapshot")
    def fleet_snapshot() -> dict[str, Any]:
        """Single-roundtrip status snapshot (metrics + services + doctor + bbr) for Fleet Health."""
        state = store.load()
        metrics = _collect_metrics()
        services = [drv.status(state).model_dump() for drv in drivers.values()]
        doctor_report = run_doctor_checks(
            cfg.data_dir, docker, list(drivers.values()), state
        ).model_dump()
        return {
            "metrics": metrics,
            "services": services,
            "doctor": doctor_report,
            "bbr": get_bbr_status(),
        }

    return app


app = create_agent_app()
