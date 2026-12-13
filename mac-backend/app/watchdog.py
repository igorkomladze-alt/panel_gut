from __future__ import annotations

import asyncio
import logging
import platform
import uuid
from collections.abc import Awaitable, Callable
from collections import deque
from datetime import datetime, timezone
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from app.db import ServerRead, ServerRepository, SettingsRepository, TunnelStatus
from app.fleet import FleetHealthReport, FleetServerHealth, collect_fleet_health
from app.proxy import AgentProxyClient
from app.ssh import SSHTunnelManager, fetch_agent_token_via_ssh
from app.ssh.tunnel import LOCAL_AGENT_ALIAS

logger = logging.getLogger(__name__)


class WatchdogSettings(BaseModel):
    auto_connect_on_startup: bool = True
    auto_reconnect: bool = True
    alerts_enabled: bool = True
    macos_notifications: bool = True
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    check_interval_seconds: int = Field(default=60, ge=20, le=600)


class WatchdogSettingsUpdate(BaseModel):
    auto_connect_on_startup: bool | None = None
    auto_reconnect: bool | None = None
    alerts_enabled: bool | None = None
    macos_notifications: bool | None = None
    telegram_enabled: bool | None = None
    telegram_bot_token: str | None = None
    clear_telegram_token: bool = False
    telegram_chat_id: str | None = None
    check_interval_seconds: int | None = Field(default=None, ge=20, le=600)


class WatchdogSettingsPublic(BaseModel):
    auto_connect_on_startup: bool
    auto_reconnect: bool
    alerts_enabled: bool
    macos_notifications: bool
    telegram_enabled: bool
    telegram_token_configured: bool
    telegram_token_preview: str
    telegram_chat_id: str
    check_interval_seconds: int


class AlertEvent(BaseModel):
    id: str
    timestamp: str
    server_id: str
    server_name: str
    level: Literal["fail", "warn", "recovered", "info"]
    title: str
    detail: str


def _mask_token(token: str) -> str:
    clean = token.strip()
    if not clean:
        return ""
    if len(clean) >= 12:
        return f"{clean[:6]}••••{clean[-4:]}"
    return "••••"


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


async def send_macos_notification(
    title: str,
    message: str,
    subtitle: str = "GutPanel",
) -> tuple[bool, str]:
    """Send a native macOS Notification Center alert via osascript (shell=False)."""
    if platform.system() != "Darwin":
        return False, "macOS уведомления доступны только на macOS"

    safe_title = _escape_applescript(title)
    safe_sub = _escape_applescript(subtitle)
    safe_msg = _escape_applescript(message)
    script = (
        f'display notification "{safe_msg}" '
        f'with title "{safe_title}" subtitle "{safe_sub}"'
    )
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            script,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        if proc.returncode != 0:
            return False, err.decode("utf-8", errors="replace").strip() or "osascript error"
        return True, "macOS уведомление отправлено"
    except Exception as exc:
        return False, str(exc)


async def send_telegram_alert(
    bot_token: str,
    chat_id: str,
    text: str,
) -> tuple[bool, str]:
    token = bot_token.strip()
    target = chat_id.strip()
    if not token or not target:
        return False, "Не указан Telegram Bot Token или Chat ID"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={"chat_id": target, "text": text, "disable_web_page_preview": True},
            )
            if resp.status_code == 200:
                return True, "Telegram-уведомление отправлено"
            return False, f"Telegram API HTTP {resp.status_code}"
    except httpx.HTTPError as exc:
        return False, f"Ошибка сети Telegram API: {exc}"


class WatchdogService:
    """Always-on Mac background controller: auto-connects tunnels, heals drops, and sends alerts."""

    SETTINGS_KEY = "watchdog_settings"

    def __init__(
        self,
        servers_repo: ServerRepository,
        settings_repo: SettingsRepository,
        tunnels: SSHTunnelManager,
        proxy: AgentProxyClient,
        connect_server_fn: Callable[[ServerRead], Awaitable[TunnelStatus]] | None = None,
        disconnect_server_fn: Callable[[str], Awaitable[TunnelStatus]] | None = None,
    ) -> None:
        self.servers_repo = servers_repo
        self.settings_repo = settings_repo
        self.tunnels = tunnels
        self.proxy = proxy
        self._connect_server_fn = connect_server_fn
        self._disconnect_server_fn = disconnect_server_fn
        self._last_overall: dict[str, str] = {}
        self._events: deque[AlertEvent] = deque(maxlen=40)
        self._last_check_at: str | None = None
        self._reconnect_count: int = 0
        self._running: bool = False

    async def _connect_server(self, srv: ServerRead) -> TunnelStatus:
        if self._connect_server_fn is not None:
            return await self._connect_server_fn(srv)
        st = await self.tunnels.connect(srv.id, srv.ssh_alias, srv.agent_port)
        if st.state == "connected" and st.local_port is not None:
            if srv.ssh_alias != LOCAL_AGENT_ALIAS:
                token = await fetch_agent_token_via_ssh(srv.ssh_alias)
                self.proxy.set_port_token(st.local_port, token)
            if st.agent_healthy:
                auth_ok, auth_err = await self.proxy.verify_auth(st.local_port)
                if not auth_ok:
                    st.agent_healthy = False
                    st.last_error = auth_err or "Ошибка авторизации vps-agent (401)"
        return st

    async def _disconnect_server(self, server_id: str) -> TunnelStatus:
        if self._disconnect_server_fn is not None:
            return await self._disconnect_server_fn(server_id)
        prev_port = self.tunnels.get_local_port(server_id)
        st = await self.tunnels.disconnect(server_id, manual=False)
        self.proxy.clear_port_token(prev_port)
        return st

    def load_settings(self) -> WatchdogSettings:
        saved = self.settings_repo.get_json(self.SETTINGS_KEY)
        if not saved:
            return WatchdogSettings()
        try:
            return WatchdogSettings(**saved)
        except Exception:
            return WatchdogSettings()

    def get_public_settings(self) -> WatchdogSettingsPublic:
        s = self.load_settings()
        return WatchdogSettingsPublic(
            auto_connect_on_startup=s.auto_connect_on_startup,
            auto_reconnect=s.auto_reconnect,
            alerts_enabled=s.alerts_enabled,
            macos_notifications=s.macos_notifications,
            telegram_enabled=s.telegram_enabled,
            telegram_token_configured=bool(s.telegram_bot_token.strip()),
            telegram_token_preview=_mask_token(s.telegram_bot_token),
            telegram_chat_id=s.telegram_chat_id,
            check_interval_seconds=s.check_interval_seconds,
        )

    def save_settings(self, payload: WatchdogSettingsUpdate) -> WatchdogSettingsPublic:
        current = self.load_settings()
        data = current.model_dump()
        for field in (
            "auto_connect_on_startup",
            "auto_reconnect",
            "alerts_enabled",
            "macos_notifications",
            "telegram_enabled",
            "telegram_chat_id",
            "check_interval_seconds",
        ):
            val = getattr(payload, field)
            if val is not None:
                data[field] = val.strip() if isinstance(val, str) else val

        if payload.clear_telegram_token:
            data["telegram_bot_token"] = ""
        elif payload.telegram_bot_token is not None and payload.telegram_bot_token.strip():
            data["telegram_bot_token"] = payload.telegram_bot_token.strip()

        validated = WatchdogSettings(**data)
        self.settings_repo.set_json(self.SETTINGS_KEY, validated.model_dump())
        return self.get_public_settings()

    def get_status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "last_check_at": self._last_check_at,
            "reconnect_count": self._reconnect_count,
            "settings": self.get_public_settings().model_dump(),
            "recent_events": [e.model_dump() for e in list(self._events)],
        }

    def _record_event(
        self,
        server_id: str,
        server_name: str,
        level: Literal["fail", "warn", "recovered", "info"],
        title: str,
        detail: str,
    ) -> AlertEvent:
        ev = AlertEvent(
            id=uuid.uuid4().hex[:10],
            timestamp=datetime.now(timezone.utc).isoformat(),
            server_id=server_id,
            server_name=server_name,
            level=level,
            title=title,
            detail=detail,
        )
        self._events.appendleft(ev)
        return ev

    async def _dispatch_alert(
        self,
        cfg: WatchdogSettings,
        title: str,
        detail: str,
    ) -> None:
        if not cfg.alerts_enabled:
            return
        if cfg.macos_notifications:
            await send_macos_notification(title=title, message=detail)
        if cfg.telegram_enabled and cfg.telegram_bot_token and cfg.telegram_chat_id:
            await send_telegram_alert(
                cfg.telegram_bot_token,
                cfg.telegram_chat_id,
                f"{title}\n{detail}",
            )

    async def startup_connect_all(self) -> int:
        cfg = self.load_settings()
        if not cfg.auto_connect_on_startup:
            return 0
        servers = self.servers_repo.list_servers()
        if not servers:
            return 0

        async def _connect_one(srv: ServerRead) -> bool:
            if self.tunnels.is_manually_disconnected(srv.id):
                return False
            st = await self._connect_server(srv)
            if st.state == "connected" and not st.agent_healthy and st.last_error:
                self._record_event(
                    server_id=srv.id,
                    server_name=srv.name,
                    level="fail",
                    title=f"Ошибка авторизации на {srv.name}",
                    detail=st.last_error,
                )
            return st.state == "connected" and st.agent_healthy

        results = await asyncio.gather(*[_connect_one(s) for s in servers], return_exceptions=True)
        connected = sum(1 for r in results if r is True)
        if connected > 0:
            self._record_event(
                server_id="fleet",
                server_name="Все VPS",
                level="info",
                title=f"Автоподключение: {connected}/{len(servers)} VPS",
                detail="SSH-туннели подняты автоматически при старте панели.",
            )
        return connected

    async def evaluate_health_report(
        self,
        report: FleetHealthReport,
        cfg: WatchdogSettings | None = None,
    ) -> list[AlertEvent]:
        settings = cfg or self.load_settings()
        triggered: list[AlertEvent] = []
        for srv in report.servers:
            ev = await self._check_transition(srv, settings)
            if ev:
                triggered.append(ev)
        self._last_check_at = report.checked_at
        return triggered

    async def _check_transition(
        self,
        srv: FleetServerHealth,
        cfg: WatchdogSettings,
    ) -> AlertEvent | None:
        prev = self._last_overall.get(srv.server_id)
        curr = srv.overall
        self._last_overall[srv.server_id] = curr

        if prev is None:
            # First observation after startup: alert only on hard failure
            if curr == "fail":
                top_issue = srv.issues[0].title if srv.issues else srv.summary_text
                ev = self._record_event(
                    srv.server_id,
                    srv.name,
                    "fail",
                    f"Проблема на {srv.name}",
                    top_issue,
                )
                await self._dispatch_alert(cfg, f"🔴 GutPanel: {srv.name}", top_issue)
                return ev
            return None

        if prev != "fail" and curr == "fail":
            top_issue = srv.issues[0].title if srv.issues else srv.summary_text
            ev = self._record_event(
                srv.server_id,
                srv.name,
                "fail",
                f"Сбой на {srv.name}",
                top_issue,
            )
            await self._dispatch_alert(cfg, f"🔴 GutPanel: сбой на {srv.name}", top_issue)
            return ev

        if prev == "fail" and curr == "ok":
            ev = self._record_event(
                srv.server_id,
                srv.name,
                "recovered",
                f"Восстановлен {srv.name}",
                srv.summary_text,
            )
            await self._dispatch_alert(cfg, f"🟢 GutPanel: {srv.name} восстановлен", srv.summary_text)
            return ev

        return None

    async def run_once(self) -> dict[str, Any]:
        cfg = self.load_settings()
        reconnected: list[str] = []

        if cfg.auto_reconnect:
            for srv in self.servers_repo.list_servers():
                if self.tunnels.is_manually_disconnected(srv.id):
                    continue
                local_port = self.tunnels.get_local_port(srv.id)
                needs_reconnect = local_port is None
                if local_port is not None:
                    healthy = await self.tunnels.check_agent_health(local_port)
                    if healthy:
                        auth_ok, auth_err = await self.proxy.verify_auth(local_port)
                        if not auth_ok and srv.ssh_alias != LOCAL_AGENT_ALIAS:
                            token = await fetch_agent_token_via_ssh(srv.ssh_alias)
                            self.proxy.set_port_token(local_port, token)
                            auth_ok, auth_err = await self.proxy.verify_auth(local_port)
                        if not auth_ok:
                            healthy = False
                            self._record_event(
                                srv.id,
                                srv.name,
                                "fail",
                                f"Ошибка авторизации {srv.name}",
                                auth_err or "vps-agent отклонил запрос (401)",
                            )
                    if not healthy:
                        await self._disconnect_server(srv.id)
                        needs_reconnect = True
                if needs_reconnect:
                    st = await self._connect_server(srv)
                    if st.state == "connected" and st.agent_healthy:
                        reconnected.append(srv.name)
                        self._reconnect_count += 1
                        self._record_event(
                            srv.id,
                            srv.name,
                            "info",
                            f"Переподключён туннель {srv.name}",
                            f"Watchdog восстановил SSH-туннель (127.0.0.1:{st.local_port}).",
                        )

        report = await collect_fleet_health(
            repo=self.servers_repo,
            tunnels=self.tunnels,
            proxy=self.proxy,
            force_security=False,
        )
        alerts = await self.evaluate_health_report(report, cfg)
        return {
            "checked_at": report.checked_at,
            "summary": report.summary.model_dump(),
            "reconnected": reconnected,
            "alerts_triggered": len(alerts),
        }

    async def send_test_alert(
        self,
        channel: Literal["macos", "telegram", "all"] = "macos",
    ) -> dict[str, Any]:
        cfg = self.load_settings()
        results: dict[str, Any] = {}
        if channel in {"macos", "all"}:
            ok, msg = await send_macos_notification(
                title="GutPanel · Тест уведомлений",
                message="Мониторинг VPS активен и готов сообщать о сбоях.",
            )
            results["macos"] = {"ok": ok, "message": msg}
        if channel in {"telegram", "all"}:
            ok, msg = await send_telegram_alert(
                cfg.telegram_bot_token,
                cfg.telegram_chat_id,
                "✅ GutPanel: тестовое уведомление мониторинга VPS доставлено.",
            )
            results["telegram"] = {"ok": ok, "message": msg}
        overall_ok = all(r["ok"] for r in results.values()) if results else False
        return {"ok": overall_ok, "results": results}

    async def run_loop(self) -> None:
        self._running = True
        try:
            await asyncio.sleep(2.0)
            try:
                await self.startup_connect_all()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Watchdog startup_connect_all failed")
                try:
                    self._record_event(
                        server_id="",
                        server_name="Watchdog",
                        level="warn",
                        title="Ошибка автоподключения при старте",
                        detail=str(exc),
                    )
                except Exception:
                    logger.exception("Watchdog failed to record startup error event")
            while True:
                sleep_seconds = 60
                try:
                    cfg = self.load_settings()
                    sleep_seconds = max(20, int(cfg.check_interval_seconds))
                    await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Watchdog run_once failed")
                    try:
                        self._record_event(
                            server_id="",
                            server_name="Watchdog",
                            level="warn",
                            title="Ошибка цикла Watchdog",
                            detail=str(exc),
                        )
                    except Exception:
                        logger.exception("Watchdog failed to record loop error event")
                await asyncio.sleep(sleep_seconds)
        finally:
            self._running = False
