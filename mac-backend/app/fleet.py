from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from app.db import ServerRead, ServerRepository
from app.proxy import AgentProxyClient, AgentProxyError
from app.ssh import ServerSecurityStatus, SSHTunnelManager, check_vps_security_via_ssh


class MacProbeResult(BaseModel):
    status: Literal["ok", "fail", "not_configured", "unchecked"] = "unchecked"
    probe_source: str = "mac"
    tcp_443_ok: bool = False
    tcp_443_rtt_ms: float | None = None
    https_ok: bool | None = None
    https_status: int | None = None
    https_rtt_ms: float | None = None
    error: str | None = None


class FleetIssue(BaseModel):
    id: str
    severity: Literal["warn", "fail"]
    title: str
    description: str
    fix_action: str = ""
    fix_label: str = ""


class FleetServiceBadge(BaseModel):
    name: str
    title: str
    enabled: bool
    running: bool
    state: str


class FleetServerHealth(BaseModel):
    server_id: str
    name: str
    ssh_alias: str
    host: str
    domain: str
    tunnel_state: str
    overall: Literal["ok", "warn", "fail", "offline"]
    summary_text: str
    from_mac: MacProbeResult
    cpu_percent: float | None = None
    ram_percent: float | None = None
    disk_percent: float | None = None
    bbr_enabled: bool | None = None
    bbr_current: str = ""
    self_steal_active: bool = False
    utls_fingerprint: str = ""
    xhttp_path: str = ""
    services: list[FleetServiceBadge] = Field(default_factory=list)
    security: ServerSecurityStatus | None = None
    doctor_checks: list[dict[str, Any]] = Field(default_factory=list)
    issues: list[FleetIssue] = Field(default_factory=list)


class FleetSummary(BaseModel):
    total: int
    ok: int
    warn: int
    fail: int
    offline: int


class FleetHealthReport(BaseModel):
    checked_at: str
    summary: FleetSummary
    servers: list[FleetServerHealth]


# In-memory cache for read-only SSH security checks (TTL 5 minutes)
_SECURITY_CACHE: dict[str, tuple[float, ServerSecurityStatus]] = {}
_SECURITY_TTL_SECONDS = 300.0


async def probe_server_from_mac(host: str, domain: str) -> MacProbeResult:
    """Measure TCP :443 reachability & RTT plus HTTPS decoy site status from the current Mac network."""
    target = (domain or host).strip()
    if not target:
        return MacProbeResult(
            status="not_configured",
            probe_source="mac",
            tcp_443_ok=False,
            error="Не указан IP или домен — сетевая проверка не выполнялась",
        )

    tcp_ok = False
    tcp_rtt: float | None = None
    err: str | None = None

    t0 = time.perf_counter()
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(target, 443), timeout=3.0)
        tcp_rtt = round((time.perf_counter() - t0) * 1000.0, 1)
        tcp_ok = True
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        del reader
    except Exception as exc:
        err = f"Порт 443 недоступен с текущего Mac: {exc}"

    https_ok: bool | None = None
    https_status: int | None = None
    https_rtt: float | None = None

    if domain.strip():
        t1 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=4.0, follow_redirects=True, trust_env=False) as client:
                resp = await client.get(f"https://{domain.strip()}/")
                https_rtt = round((time.perf_counter() - t1) * 1000.0, 1)
                https_status = resp.status_code
                https_ok = 200 <= resp.status_code < 400
        except Exception as exc:
            https_ok = False
            if not err:
                err = f"HTTPS-заглушка не отвечает: {exc}"

    return MacProbeResult(
        status="ok" if tcp_ok else "fail",
        probe_source="mac",
        tcp_443_ok=tcp_ok,
        tcp_443_rtt_ms=tcp_rtt,
        https_ok=https_ok,
        https_status=https_status,
        https_rtt_ms=https_rtt,
        error=err,
    )


async def _get_cached_security(
    server: ServerRead, force: bool = False
) -> ServerSecurityStatus:
    now = time.monotonic()
    cached = _SECURITY_CACHE.get(server.id)
    if not force and cached and (now - cached[0]) < _SECURITY_TTL_SECONDS:
        return cached[1]
    res = await check_vps_security_via_ssh(server.ssh_alias, timeout=10.0)
    _SECURITY_CACHE[server.id] = (now, res)
    return res


def invalidate_security_cache(server_id: str) -> None:
    _SECURITY_CACHE.pop(server_id, None)


async def _read_agent_diagnostics(
    local_port: int, proxy: AgentProxyClient
) -> tuple[dict[str, Any], dict[str, AgentProxyError]]:
    try:
        return await proxy.request(local_port, "GET", "api/snapshot", timeout_override=25.0), {}
    except AgentProxyError as exc:
        if exc.status_code != 404:
            return {}, {"snapshot": exc}

    # Older agents expose the same diagnostics through separate endpoints.
    paths = {
        "metrics": "api/system/metrics",
        "services": "api/services",
        "doctor": "api/doctor",
        "bbr": "api/tools/bbr",
    }
    results = await asyncio.gather(
        *(proxy.request(local_port, "GET", path, timeout_override=12.0) for path in paths.values()),
        return_exceptions=True,
    )
    diagnostics: dict[str, Any] = {}
    errors: dict[str, AgentProxyError] = {}
    for key, result in zip(paths, results, strict=True):
        if isinstance(result, AgentProxyError):
            errors[key] = result
        elif isinstance(result, BaseException):
            raise result
        else:
            diagnostics[key] = result
    return diagnostics, errors


async def _inspect_single_server(
    srv: ServerRead,
    tunnels: SSHTunnelManager,
    proxy: AgentProxyClient,
    force_security: bool,
) -> FleetServerHealth:
    tunnel = await tunnels.get_status(srv.id, check_health=False)
    local_port = tunnels.get_local_port(srv.id)

    mac_probe_task = asyncio.create_task(probe_server_from_mac(srv.host, srv.domain))
    sec_task = asyncio.create_task(_get_cached_security(srv, force=force_security))

    issues: list[FleetIssue] = []
    services: list[FleetServiceBadge] = []
    doctor_checks: list[dict[str, Any]] = []
    cpu_pct: float | None = None
    ram_pct: float | None = None
    disk_pct: float | None = None
    bbr_enabled: bool | None = None
    bbr_current = ""
    self_steal_active = False
    utls_fp = ""
    xhttp_path = ""

    if local_port is not None:
        diagnostics, errors = await _read_agent_diagnostics(local_port, proxy)
        metrics_res = diagnostics.get("metrics")
        if metrics_res is None and "metrics" not in errors:
            try:
                metrics_res = await proxy.request(
                    local_port, "GET", "api/system/metrics", timeout_override=5.0
                )
            except AgentProxyError as exc:
                errors["metrics"] = exc
        if (
            metrics_res is not None
            and "services" not in diagnostics
            and "services" not in errors
        ):
            try:
                diagnostics["services"] = await proxy.request(
                    local_port, "GET", "api/services", timeout_override=5.0
                )
            except AgentProxyError:
                pass

        if metrics_res is not None:
            cpu_pct = float(metrics_res.get("cpu_percent", 0.0))
            ram_pct = float(metrics_res.get("memory", {}).get("percent", 0.0))
            disk_pct = float(metrics_res.get("disk", {}).get("percent", 0.0))
        bbr_res = diagnostics.get("bbr")
        if bbr_res is not None:
            bbr_enabled = bool(bbr_res.get("enabled", False))
            bbr_current = str(bbr_res.get("current", ""))

        for item in diagnostics.get("services", []):
            services.append(
                FleetServiceBadge(
                    name=item["name"],
                    title=item["title"],
                    enabled=bool(item["enabled"]),
                    running=bool(item["running"]),
                    state=str(item["state"]),
                )
            )
            det = item.get("details") or {}
            if item["name"] == "xray":
                self_steal_active = bool(det.get("self_steal_active", False))
                utls_fp = str(det.get("utls_fingerprint", ""))
                xhttp_path = str(det.get("path", ""))
            elif item["name"] == "gateway" and not self_steal_active:
                self_steal_active = bool(det.get("self_steal_active", False))

        doctor_checks = list(diagnostics.get("doctor", {}).get("checks") or [])
        for chk in doctor_checks:
            st = chk.get("status")
            if st in {"warn", "fail"}:
                issues.append(
                    FleetIssue(
                        id=f"doctor_{chk.get('id', 'check')}",
                        severity="fail" if st == "fail" else "warn",
                        title=str(chk.get("title", "Проверка")),
                        description=str(chk.get("summary", "")),
                        fix_action=str(chk.get("fix_action", "")),
                        fix_label=str(chk.get("fix_label", "")),
                    )
                )

        if "metrics" in errors:
            issues.append(
                FleetIssue(
                    id="agent_unreachable",
                    severity="fail",
                    title="Агент на сервере не отвечает",
                    description=errors["metrics"].detail,
                    fix_action="connect_tunnel",
                    fix_label="Переподключить туннель",
                )
            )
        elif errors:
            issues.append(
                FleetIssue(
                    id="agent_diagnostics_incomplete",
                    severity="warn",
                    title="Полная диагностика недоступна",
                    description=f"Агент ответил на запрос метрик. {next(iter(errors.values())).detail}",
                )
            )
    else:
        issues.append(
            FleetIssue(
                id="tunnel_disconnected",
                severity="warn",
                title="SSH-туннель не подключён",
                description="Откройте туннель, чтобы видеть нагрузку, сервисы и проверки Doctor.",
                fix_action="connect_tunnel",
                fix_label="Подключить",
            )
        )

    mac_probe = await mac_probe_task
    security = await sec_task

    if mac_probe.status == "not_configured":
        issues.append(
            FleetIssue(
                id="probe_not_configured",
                severity="warn",
                title="IP или домен сервера не указаны",
                description="Сетевая проверка порта 443 с этого Mac не выполнялась — укажите IP или домен в настройках сервера.",
            )
        )
    elif mac_probe.status == "fail":
        issues.append(
            FleetIssue(
                id="rf_probe_443",
                severity="fail",
                title="Порт 443 не отвечает с этого Mac",
                description=mac_probe.error or "Замер выполнен с текущей сети Mac (не является проверкой VPN-протокола).",
            )
        )
    elif mac_probe.https_ok is False:
        issues.append(
            FleetIssue(
                id="rf_probe_https",
                severity="warn",
                title="Сайт-заглушка HTTPS не отвечает",
                description=mac_probe.error or f"HTTP {mac_probe.https_status}",
                fix_action="restart_service:gateway",
                fix_label="Перезапустить Gateway",
            )
        )

    if security.reachable:
        if security.password_auth == "yes" or security.ufw_status != "active":
            issues.append(
                FleetIssue(
                    id="vps_hardening",
                    severity="warn",
                    title="Базовая защита VPS не включена полностью",
                    description=(
                        f"SSH по паролю: {security.password_auth}, "
                        f"UFW: {security.ufw_status}, fail2ban: {security.fail2ban_status}"
                    ),
                    fix_action="harden_vps",
                    fix_label="Усилить защиту",
                )
            )

    if local_port is None:
        if mac_probe.status == "not_configured":
            overall: Literal["ok", "warn", "fail", "offline"] = "offline"
            summary_text = "Туннель закрыт, IP/домен не настроены (проверка не выполнялась)"
        elif mac_probe.status == "fail":
            overall = "fail"
            summary_text = "Порт 443 не отвечает с этого Mac, туннель управления закрыт"
        else:
            overall = "offline"
            summary_text = "Порт 443 отвечает с этого Mac, туннель управления закрыт"
    elif any(i.severity == "fail" for i in issues):
        overall = "fail"
        summary_text = f"Есть критичные проблемы ({sum(1 for i in issues if i.severity == 'fail')})"
    elif issues:
        overall = "warn"
        summary_text = f"Работает, но есть замечания ({len(issues)})"
    else:
        overall = "ok"
        rtt_part = f" · TCP 443 с Mac {mac_probe.tcp_443_rtt_ms} мс" if mac_probe.tcp_443_rtt_ms else ""
        summary_text = f"Все сервисы и защита в норме{rtt_part}"

    return FleetServerHealth(
        server_id=srv.id,
        name=srv.name,
        ssh_alias=srv.ssh_alias,
        host=srv.host,
        domain=srv.domain,
        tunnel_state=tunnel.state,
        overall=overall,
        summary_text=summary_text,
        from_mac=mac_probe,
        cpu_percent=cpu_pct,
        ram_percent=ram_pct,
        disk_percent=disk_pct,
        bbr_enabled=bbr_enabled,
        bbr_current=bbr_current,
        self_steal_active=self_steal_active,
        utls_fingerprint=utls_fp,
        xhttp_path=xhttp_path,
        services=services,
        security=security,
        doctor_checks=doctor_checks,
        issues=issues,
    )


async def collect_fleet_health(
    repo: ServerRepository,
    tunnels: SSHTunnelManager,
    proxy: AgentProxyClient,
    force_security: bool = False,
) -> FleetHealthReport:
    servers = repo.list_servers()
    results = await asyncio.gather(
        *[
            _inspect_single_server(srv, tunnels, proxy, force_security)
            for srv in servers
        ]
    )
    summary = FleetSummary(
        total=len(results),
        ok=sum(1 for r in results if r.overall == "ok"),
        warn=sum(1 for r in results if r.overall == "warn"),
        fail=sum(1 for r in results if r.overall == "fail"),
        offline=sum(1 for r in results if r.overall == "offline"),
    )
    return FleetHealthReport(
        checked_at=datetime.now(timezone.utc).isoformat(),
        summary=summary,
        servers=list(results),
    )


_fleet_logger = logging.getLogger("vpspanel.fleet")


class FleetHealthCache:
    """In-memory snapshot cache + SSE pub/sub for instant dashboard loads."""

    def __init__(
        self,
        *,
        stale_after_seconds: float = 15.0,
        max_cache_age_seconds: float = 60.0,
    ) -> None:
        self._stale_after = stale_after_seconds
        self._max_age = max_cache_age_seconds
        self._latest: FleetHealthReport | None = None
        self._updated_at: float = 0.0
        self._lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[FleetHealthReport]] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def get_latest(self) -> FleetHealthReport | None:
        return self._latest

    def invalidate(self) -> None:
        self._updated_at = 0.0

    def subscribe(self) -> asyncio.Queue[FleetHealthReport]:
        q: asyncio.Queue[FleetHealthReport] = asyncio.Queue(maxsize=8)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[FleetHealthReport]) -> None:
        self._subscribers.discard(q)

    def _publish(self, report: FleetHealthReport) -> None:
        for q in list(self._subscribers):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(report)
            except Exception:
                self._subscribers.discard(q)

    async def refresh(
        self,
        repo: ServerRepository,
        tunnels: SSHTunnelManager,
        proxy: AgentProxyClient,
        watchdog: Any = None,
        *,
        force_security: bool = False,
    ) -> FleetHealthReport:
        async with self._lock:
            report = await collect_fleet_health(
                repo=repo,
                tunnels=tunnels,
                proxy=proxy,
                force_security=force_security,
            )
            if watchdog is not None:
                await watchdog.evaluate_health_report(report)
            self._latest = report
            self._updated_at = time.monotonic()
            self._publish(report)
            return report

    def trigger_background_refresh(
        self,
        repo: ServerRepository,
        tunnels: SSHTunnelManager,
        proxy: AgentProxyClient,
        watchdog: Any = None,
    ) -> None:
        if self._lock.locked():
            return

        async def _run() -> None:
            try:
                await self.refresh(repo, tunnels, proxy, watchdog=watchdog)
            except Exception:
                _fleet_logger.debug("Background fleet refresh failed", exc_info=True)

        task = asyncio.create_task(_run())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def get_or_refresh(
        self,
        repo: ServerRepository,
        tunnels: SSHTunnelManager,
        proxy: AgentProxyClient,
        watchdog: Any = None,
        *,
        fresh: bool = False,
        force_security: bool = False,
    ) -> FleetHealthReport:
        now = time.monotonic()
        age = now - self._updated_at if self._latest is not None else float("inf")
        if (
            not fresh
            and not force_security
            and self._latest is not None
            and age < self._max_age
        ):
            if age >= self._stale_after:
                self.trigger_background_refresh(repo, tunnels, proxy, watchdog=watchdog)
            return self._latest
        return await self.refresh(
            repo,
            tunnels,
            proxy,
            watchdog=watchdog,
            force_security=force_security,
        )

    async def run_loop(
        self,
        repo: ServerRepository,
        tunnels: SSHTunnelManager,
        proxy: AgentProxyClient,
        watchdog: Any = None,
        *,
        interval_seconds: float = 15.0,
    ) -> None:
        # Initial warm-up shortly after startup so tunnels can establish first.
        await asyncio.sleep(2.0)
        while True:
            next_sleep = interval_seconds
            try:
                if repo.list_servers():
                    report = await self.refresh(repo, tunnels, proxy, watchdog=watchdog)
                    has_warming = any(
                        s.overall == "offline"
                        or any(i.id == "agent_diagnostics_incomplete" for i in s.issues)
                        for s in report.servers
                    )
                    if has_warming:
                        next_sleep = min(interval_seconds, 5.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                _fleet_logger.debug("Fleet cache loop iteration failed", exc_info=True)
            await asyncio.sleep(next_sleep)
