import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Bell,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  Globe,
  HardDrive,
  KeyRound,
  Lock,
  MemoryStick,
  PlugZap,
  RefreshCw,
  Send,
  Settings2,
  ShieldCheck,
  Wifi,
  WifiOff,
  Wrench,
  XCircle,
} from "lucide-react";
import { api } from "../api/client";
import { ConfirmDialog, MetricBar as SharedMetricBar } from "../components/ui";
import type {
  FleetHealthReport,
  FleetServerHealth,
  ServerItem,
  WatchdogStatus,
} from "../types";

interface DiagnosticsPageProps {
  server: ServerItem | null;
  servers: ServerItem[];
  onRefreshServers: () => Promise<void>;
}

const SHORT_SERVICE_NAMES: Record<string, string> = {
  gateway: "Gateway",
  xray: "Xray",
  hysteria2: "Hysteria2",
  amneziawg: "AmneziaWG",
  warp: "WARP",
  adguard: "AdGuard",
};

function overallBadge(overall: FleetServerHealth["overall"]) {
  if (overall === "ok") {
    return {
      label: "Всё в норме",
      pill: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30",
      border: "border-zinc-200 dark:border-zinc-800",
      dot: "bg-emerald-500",
    };
  }
  if (overall === "warn") {
    return {
      label: "Есть замечания",
      pill: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
      border: "border-amber-500/30",
      dot: "bg-amber-500",
    };
  }
  if (overall === "offline") {
    return {
      label: "Туннель закрыт",
      pill: "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300 border-zinc-300 dark:border-zinc-700",
      border: "border-zinc-200 dark:border-zinc-800",
      dot: "bg-zinc-400",
    };
  }
  return {
    label: "Проблема",
    pill: "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30",
    border: "border-rose-500/40",
    dot: "bg-rose-500",
  };
}

function MetricBar({
  label,
  value,
  icon,
}: {
  label: string;
  value: number | null;
  icon: React.ReactNode;
}) {
  return (
    <SharedMetricBar
      label={label}
      value={value}
      icon={icon}
      showValue
      height="sm"
    />
  );
}

export function DiagnosticsPage({
  servers,
  onRefreshServers,
}: DiagnosticsPageProps) {
  const [fleet, setFleet] = useState<FleetHealthReport | null>(null);
  const [pendingFix, setPendingFix] = useState<{
    serverId: string;
    serverName: string;
    fixAction: string;
    title: string;
  } | null>(null);
  const [watchdog, setWatchdog] = useState<WatchdogStatus | null>(null);
  const [watchdogOpen, setWatchdogOpen] = useState(false);
  const [tgTokenInput, setTgTokenInput] = useState("");
  const [tgChatIdInput, setTgChatIdInput] = useState("");
  const [wdAutoConnect, setWdAutoConnect] = useState(true);
  const [wdAutoReconnect, setWdAutoReconnect] = useState(true);
  const [wdAlertsEnabled, setWdAlertsEnabled] = useState(true);
  const [wdMacosNotif, setWdMacosNotif] = useState(true);
  const [wdTgEnabled, setWdTgEnabled] = useState(false);
  const [wdInterval, setWdInterval] = useState(60);
  const [loading, setLoading] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(() => {
    try {
      return window.localStorage.getItem("gutpanel.diagnosticsAutoRefresh") !== "0";
    } catch {
      return true;
    }
  });
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [sshPorts, setSshPorts] = useState<Record<string, string>>({});
  const [keepOldPort, setKeepOldPort] = useState(true);
  const [pendingSshPort, setPendingSshPort] = useState<{
    srv: FleetServerHealth;
    portNum: number;
  } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const toggleAutoRefresh = () => {
    const next = !autoRefresh;
    setAutoRefresh(next);
    try {
      window.localStorage.setItem("gutpanel.diagnosticsAutoRefresh", next ? "1" : "0");
    } catch {
      // The switch stays usable if browser storage is unavailable.
    }
  };

  const loadFleet = useCallback(async (forceSecurity = false, silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [report, wd] = await Promise.all([
        api.getFleetHealth(forceSecurity),
        api.getWatchdogStatus().catch(() => null),
      ]);
      setFleet(report);
      if (wd) {
        setWatchdog(wd);
        if (!silent) {
          setWdAutoConnect(wd.settings.auto_connect_on_startup);
          setWdAutoReconnect(wd.settings.auto_reconnect);
          setWdAlertsEnabled(wd.settings.alerts_enabled);
          setWdMacosNotif(wd.settings.macos_notifications);
          setWdTgEnabled(wd.settings.telegram_enabled);
          setTgChatIdInput(wd.settings.telegram_chat_id);
          setWdInterval(wd.settings.check_interval_seconds);
        }
      }
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Не удалось выполнить авто-диагностику"
      );
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  // Auto-run immediately when Diagnostics tab opens
  useEffect(() => {
    void loadFleet(false, false);
  }, [loadFleet, servers.length]);

  // Automatic 30s background polling while page is open
  useEffect(() => {
    if (!autoRefresh) return;
    const timer = window.setInterval(() => {
      void loadFleet(false, true);
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, loadFleet]);

  const handleConnectAll = async () => {
    setBusyAction("connect-all");
    setError(null);
    setNotice(null);
    try {
      const res = await api.connectAllServers();
      await onRefreshServers();
      await loadFleet(false, false);
      const sshCount = res.ssh_connected ?? res.connected;
      const readyCount = res.agent_ready ?? res.connected;
      const appliedCount = res.clients_applied;
      const failedNotes = res.results
        .filter((r) => !(r.agent_ready ?? r.state === "connected"))
        .map((r) => `${r.name}: ${r.error || r.state}`);
      const parts = [
        `SSH открыт: ${sshCount} из ${res.total}`,
        `Агент готов: ${readyCount} из ${res.total}`,
      ];
      if (typeof appliedCount === "number") {
        parts.push(`Состояние применено: ${appliedCount} из ${res.total}`);
      }
      if (failedNotes.length > 0) {
        setError(`${parts.join(" · ")}. Причины: ${failedNotes.join("; ")}`);
      } else {
        setNotice(parts.join(" · "));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка подключения серверов");
    } finally {
      setBusyAction(null);
    }
  };

  const handleFixIssue = async (serverId: string, fixAction: string) => {
    const key = `${serverId}:${fixAction}`;
    setBusyAction(key);
    setError(null);
    setNotice(null);
    try {
      const res = await api.runDoctorFix(serverId, fixAction);
      setNotice(res.message);
      await onRefreshServers();
      await loadFleet(fixAction === "harden_vps", false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось исправить проблему");
    } finally {
      setBusyAction(null);
    }
  };

  const requestChangeSshPort = (srv: FleetServerHealth) => {
    const raw = sshPorts[srv.server_id] ?? "2222";
    const portNum = Number(raw);
    if (!Number.isInteger(portNum) || portNum < 1024 || portNum > 65535) {
      setError("Укажите порт в диапазоне 1024–65535");
      return;
    }
    setError(null);
    setPendingSshPort({ srv, portNum });
  };

  const handleChangeSshPort = async (srv: FleetServerHealth, portNum: number) => {
    setBusyAction(`${srv.server_id}:ssh-port`);
    setError(null);
    setNotice(null);
    try {
      const res = await api.changeServerSshPort(srv.server_id, portNum, keepOldPort);
      setNotice(res.message);
      await loadFleet(true, false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сменить SSH-порт");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveWatchdog = async () => {
    setBusyAction("watchdog:save");
    setError(null);
    setNotice(null);
    try {
      await api.updateWatchdogSettings({
        auto_connect_on_startup: wdAutoConnect,
        auto_reconnect: wdAutoReconnect,
        alerts_enabled: wdAlertsEnabled,
        macos_notifications: wdMacosNotif,
        telegram_enabled: wdTgEnabled,
        telegram_bot_token: tgTokenInput.trim() || undefined,
        telegram_chat_id: tgChatIdInput.trim(),
        check_interval_seconds: wdInterval,
      });
      setTgTokenInput("");
      const fresh = await api.getWatchdogStatus();
      setWatchdog(fresh);
      setNotice("Настройки Watchdog и уведомлений сохранены.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить настройки Watchdog");
    } finally {
      setBusyAction(null);
    }
  };

  const handleTestAlert = async (channel: "macos" | "telegram") => {
    setBusyAction(`watchdog:test:${channel}`);
    setError(null);
    setNotice(null);
    try {
      const res = await api.testWatchdogAlert(channel);
      const item = res.results[channel];
      if (item?.ok) {
        setNotice(item.message);
      } else {
        setError(item?.message ?? "Не удалось отправить тестовое уведомление");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка отправки уведомления");
    } finally {
      setBusyAction(null);
    }
  };

  const toggleExpand = (id: string) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const checkedTime = fleet
    ? new Date(fleet.checked_at).toLocaleTimeString("ru-RU", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "—";

  const hasOffline = Boolean(fleet && fleet.summary.offline > 0);

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
              Мониторинг и диагностика всех VPS
            </h1>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
              Авто-проверка
            </span>
          </div>
          <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
            Проверки с этого Mac: TCP 443, отдельно HTTPS заглушки, затем состояние стека на узле.
            Это не проверка из другой сети и не клиентское подключение.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={toggleAutoRefresh}
            aria-pressed={autoRefresh}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition ${
              autoRefresh
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                : "border-zinc-300 text-zinc-600 dark:border-zinc-700 dark:text-zinc-400"
            }`}
          >
            <Activity className="h-3.5 w-3.5" />
            Авто 30с: {autoRefresh ? "Вкл" : "Выкл"}
          </button>

          {hasOffline && (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void handleConnectAll()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <PlugZap className="h-3.5 w-3.5" />
              {busyAction === "connect-all" ? "Подключаю..." : "Подключить все VPS"}
            </button>
          )}

          <button
            type="button"
            disabled={loading || busyAction !== null}
            onClick={() => void loadFleet(true, false)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Проверить сейчас
          </button>
        </div>
      </div>

      {/* Fleet Summary Strip */}
      {fleet && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/60">
            <div className="text-xs text-zinc-500 dark:text-zinc-400">Всего серверов</div>
            <div className="font-mono-tabular mt-1 text-2xl font-semibold text-zinc-900 dark:text-zinc-100">
              {fleet.summary.total}
            </div>
            <div className="mt-1 text-[11px] text-zinc-500 dark:text-zinc-400">
              Проверено в {checkedTime}
            </div>
          </div>

          <div className="rounded-2xl border border-emerald-500/25 bg-emerald-500/5 p-4">
            <div className="text-xs text-emerald-700 dark:text-emerald-400">Всё в норме</div>
            <div className="font-mono-tabular mt-1 text-2xl font-semibold text-emerald-700 dark:text-emerald-300">
              {fleet.summary.ok}
            </div>
            <div className="mt-1 text-[11px] text-emerald-700/80 dark:text-emerald-400/80">
              Стек и защита активны
            </div>
          </div>

          <div className="rounded-2xl border border-amber-500/25 bg-amber-500/5 p-4">
            <div className="text-xs text-amber-700 dark:text-amber-300">Есть замечания</div>
            <div className="font-mono-tabular mt-1 text-2xl font-semibold text-amber-700 dark:text-amber-300">
              {fleet.summary.warn}
            </div>
            <div className="mt-1 text-[11px] text-amber-700/80 dark:text-amber-400/80">
              Можно починить в 1 клик
            </div>
          </div>

          <div className="rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/60">
            <div className="text-xs text-zinc-500 dark:text-zinc-400">Проблемы / Офлайн</div>
            <div className="font-mono-tabular mt-1 text-2xl font-semibold text-zinc-900 dark:text-zinc-100">
              {fleet.summary.fail + fleet.summary.offline}
            </div>
            <div className="mt-1 text-[11px] text-zinc-500 dark:text-zinc-400">
              {fleet.summary.fail} сбоев · {fleet.summary.offline} без туннеля
            </div>
          </div>
        </div>
      )}

      {/* Watchdog & Alerts Bar */}
      {watchdog && (
        <div className="rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/60">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="inline-flex items-center gap-1.5 font-semibold text-zinc-900 dark:text-zinc-100">
                <Bell className="h-3.5 w-3.5 text-indigo-500" />
                Фоновый Watchdog и алерты
              </span>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  watchdog.running
                    ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
                    : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                }`}
              >
                Фоновый цикл: {watchdog.running ? "Работает" : "Остановлен"}
              </span>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  watchdog.running && watchdog.settings.auto_reconnect
                    ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
                    : "bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400"
                }`}
              >
                Авто-туннели:{" "}
                {watchdog.running && watchdog.settings.auto_reconnect
                  ? "Вкл"
                  : watchdog.settings.auto_reconnect
                    ? "Ожидает запуска"
                    : "Выкл"}
              </span>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  watchdog.settings.alerts_enabled && watchdog.settings.macos_notifications
                    ? "bg-sky-500/12 text-sky-700 dark:text-sky-300"
                    : "bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400"
                }`}
              >
                macOS: {watchdog.settings.alerts_enabled && watchdog.settings.macos_notifications ? "Вкл" : "Выкл"}
              </span>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  watchdog.settings.telegram_enabled && watchdog.settings.telegram_token_configured
                    ? "bg-indigo-500/12 text-indigo-700 dark:text-indigo-300"
                    : "bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400"
                }`}
              >
                Telegram:{" "}
                {watchdog.settings.telegram_enabled && watchdog.settings.telegram_token_configured
                  ? "Вкл"
                  : "Выкл"}
              </span>
              {watchdog.reconnect_count > 0 && (
                <span className="font-mono-tabular text-[11px] text-zinc-500 dark:text-zinc-400">
                  Переподключений: {watchdog.reconnect_count}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void handleTestAlert("macos")}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-300 px-2.5 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                <Bell className="h-3.5 w-3.5" />
                Тест macOS
              </button>
              <button
                type="button"
                onClick={() => setWatchdogOpen((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-300 px-2.5 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                <Settings2 className="h-3.5 w-3.5" />
                {watchdogOpen ? "Скрыть" : "Настроить"}
              </button>
            </div>
          </div>

          {watchdogOpen && (
            <div className="mt-4 space-y-4 border-t border-zinc-200 pt-4 dark:border-zinc-800">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={wdAutoConnect}
                    onChange={(e) => setWdAutoConnect(e.target.checked)}
                  />
                  Автоподключать все VPS при старте Mac
                </label>
                <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={wdAutoReconnect}
                    onChange={(e) => setWdAutoReconnect(e.target.checked)}
                  />
                  Автопереподключение при обрыве SSH
                </label>
                <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={wdAlertsEnabled}
                    onChange={(e) => setWdAlertsEnabled(e.target.checked)}
                  />
                  Алерты при сбое и восстановлении VPS
                </label>
                <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={wdMacosNotif}
                    onChange={(e) => setWdMacosNotif(e.target.checked)}
                  />
                  Уведомления в macOS
                </label>
                <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={wdTgEnabled}
                    onChange={(e) => setWdTgEnabled(e.target.checked)}
                  />
                  Дублировать алерты в Telegram
                </label>
                <div className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                  <span>Интервал проверки:</span>
                  <select
                    value={wdInterval}
                    onChange={(e) => setWdInterval(Number(e.target.value))}
                    className="rounded border border-zinc-300 bg-zinc-50 px-2 py-1 font-mono text-xs dark:border-zinc-700 dark:bg-zinc-950"
                  >
                    <option value={30}>30 сек</option>
                    <option value={60}>60 сек</option>
                    <option value={120}>2 мин</option>
                    <option value={300}>5 мин</option>
                  </select>
                </div>
              </div>

              {wdTgEnabled && (
                <div className="grid grid-cols-1 gap-3 rounded-xl border border-zinc-200 bg-zinc-50 p-3 sm:grid-cols-2 dark:border-zinc-800 dark:bg-zinc-950/70">
                  <div>
                    <label className="block text-[11px] font-medium text-zinc-600 dark:text-zinc-400">
                      Telegram Bot Token{" "}
                      {watchdog.settings.telegram_token_configured
                        ? `(сохранён: ${watchdog.settings.telegram_token_preview})`
                        : "(не задан)"}
                    </label>
                    <input
                      type="password"
                      value={tgTokenInput}
                      onChange={(e) => setTgTokenInput(e.target.value)}
                      placeholder="Оставьте пустым, чтобы не менять токен"
                      className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-2.5 py-1.5 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-medium text-zinc-600 dark:text-zinc-400">
                      Telegram Chat ID
                    </label>
                    <div className="mt-1 flex gap-2">
                      <input
                        type="text"
                        value={tgChatIdInput}
                        onChange={(e) => setTgChatIdInput(e.target.value)}
                        placeholder="Например: 123456789"
                        className="flex-1 rounded-lg border border-zinc-300 bg-white px-2.5 py-1.5 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
                      />
                      <button
                        type="button"
                        disabled={busyAction !== null || !watchdog.settings.telegram_token_configured}
                        onClick={() => void handleTestAlert("telegram")}
                        className="inline-flex items-center gap-1 rounded-lg border border-zinc-300 px-2.5 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
                      >
                        <Send className="h-3 w-3" />
                        Тест TG
                      </button>
                    </div>
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] text-zinc-500 dark:text-zinc-400">
                  Если сервер перестанет отвечать с Mac на порту 443 или упадёт контейнер, придёт уведомление.
                </span>
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={() => void handleSaveWatchdog()}
                  className="rounded-lg bg-zinc-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
                >
                  {busyAction === "watchdog:save" ? "Сохраняю..." : "Сохранить"}
                </button>
              </div>

              {watchdog.recent_events.length > 0 && (
                <div className="space-y-1 border-t border-zinc-200 pt-3 dark:border-zinc-800">
                  <div className="text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                    Последние события мониторинга:
                  </div>
                  {watchdog.recent_events.slice(0, 5).map((ev) => (
                    <div
                      key={ev.id}
                      className="flex items-center justify-between gap-2 rounded-lg bg-zinc-50 px-2.5 py-1.5 text-[11px] dark:bg-zinc-950/70"
                    >
                      <span className="truncate text-zinc-700 dark:text-zinc-300">
                        <strong>{ev.title}</strong> — {ev.detail}
                      </span>
                      <span className="font-mono-tabular shrink-0 text-zinc-400">
                        {new Date(ev.timestamp).toLocaleTimeString("ru-RU", {
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-700 dark:text-rose-300">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-300">
          {notice}
        </div>
      )}

      {loading && !fleet && (
        <div className="rounded-2xl border border-zinc-200 bg-white p-8 text-center text-sm text-zinc-500 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-400">
          Проверяю доступность всех серверов с Mac, работу контейнеров и защиту VPS...
        </div>
      )}

      {fleet && fleet.servers.length === 0 && (
        <div className="rounded-2xl border border-dashed border-zinc-300 p-8 text-center text-sm text-zinc-500 dark:border-zinc-800 dark:text-zinc-400">
          В панели пока нет серверов. Добавьте первый VPS в боковом меню слева.
        </div>
      )}

      {/* Server Health Cards */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {fleet?.servers.map((srv) => {
          const badge = overallBadge(srv.overall);
          const expanded = Boolean(expandedIds[srv.server_id]);
          const sshPortVal = sshPorts[srv.server_id] ?? "2222";
          const sec = srv.security;

          return (
            <div
              key={srv.server_id}
              className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-xs dark:bg-zinc-900/60 ${badge.border}`}
            >
              <div className="space-y-4">
                {/* Card Header */}
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className={`h-2.5 w-2.5 rounded-full ${badge.dot}`} />
                      <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                        {srv.name}
                      </h2>
                    </div>
                    <p className="font-mono-tabular mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                      {srv.domain || srv.host || srv.ssh_alias}
                      {srv.domain && srv.host ? ` · ${srv.host}` : ""}
                    </p>
                  </div>
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${badge.pill}`}
                  >
                    {badge.label}
                  </span>
                </div>

                {/* Plain-language Status Line */}
                <div className="rounded-xl bg-zinc-50 px-3.5 py-2.5 text-xs text-zinc-700 dark:bg-zinc-950/70 dark:text-zinc-300">
                  {srv.summary_text}
                </div>

                {/* RF / Mac Reachability Probe */}
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div className="flex items-center justify-between rounded-xl border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800">
                    <span className="inline-flex items-center gap-1.5 text-zinc-600 dark:text-zinc-400">
                      {srv.from_mac.tcp_443_ok ? (
                        <Wifi className="h-3.5 w-3.5 text-emerald-500" />
                      ) : (
                        <WifiOff className="h-3.5 w-3.5 text-rose-500" />
                      )}
                      TCP 443 с этого Mac
                    </span>
                    <span
                      className={`font-mono-tabular font-medium ${
                        srv.from_mac.tcp_443_ok
                          ? "text-emerald-700 dark:text-emerald-400"
                          : "text-rose-600 dark:text-rose-400"
                      }`}
                    >
                      {srv.from_mac.tcp_443_ok
                        ? `${srv.from_mac.tcp_443_rtt_ms ?? "—"} мс`
                        : "недоступен"}
                    </span>
                  </div>

                  <div className="flex items-center justify-between rounded-xl border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800">
                    <span className="inline-flex items-center gap-1.5 text-zinc-600 dark:text-zinc-400">
                      <Globe className="h-3.5 w-3.5 text-sky-500" />
                      HTTPS с этого Mac
                    </span>
                    <span
                      className={`font-mono-tabular font-medium ${
                        srv.from_mac.https_ok === true
                          ? "text-emerald-700 dark:text-emerald-400"
                          : srv.from_mac.https_ok === false
                            ? "text-amber-600 dark:text-amber-400"
                            : "text-zinc-500"
                      }`}
                    >
                      {srv.from_mac.https_ok === true
                        ? `HTTPS ${srv.from_mac.https_status}`
                        : srv.from_mac.https_ok === false
                          ? "ошибка"
                          : "без домена"}
                    </span>
                  </div>
                </div>

                {/* Resource Bars */}
                <div className="grid grid-cols-3 gap-3">
                  <MetricBar
                    label="CPU"
                    value={srv.cpu_percent}
                    icon={<Cpu className="h-3 w-3" />}
                  />
                  <MetricBar
                    label="RAM"
                    value={srv.ram_percent}
                    icon={<MemoryStick className="h-3 w-3" />}
                  />
                  <MetricBar
                    label="Диск"
                    value={srv.disk_percent}
                    icon={<HardDrive className="h-3 w-3" />}
                  />
                </div>

                {/* Services Chips */}
                {srv.services.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {srv.services.map((svc) => (
                      <span
                        key={svc.name}
                        className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium ${
                          svc.running
                            ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
                            : !svc.enabled
                              ? "bg-zinc-100 text-zinc-400 dark:bg-zinc-800/70 dark:text-zinc-500"
                              : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                        }`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${
                            svc.running
                              ? "bg-emerald-500"
                              : !svc.enabled
                                ? "bg-zinc-400"
                                : "bg-rose-500"
                          }`}
                        />
                        {SHORT_SERVICE_NAMES[svc.name] ?? svc.name}
                      </span>
                    ))}
                  </div>
                )}

                {/* Security & Stealth Strip */}
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  {srv.self_steal_active && (
                    <span className="inline-flex items-center gap-1 rounded-md bg-sky-500/12 px-2 py-0.5 font-medium text-sky-700 dark:text-sky-300">
                      <ShieldCheck className="h-3 w-3" />
                      Self-Steal{srv.utls_fingerprint ? ` · ${srv.utls_fingerprint}` : ""}
                    </span>
                  )}
                  {srv.bbr_enabled && (
                    <span className="rounded-md bg-emerald-500/12 px-2 py-0.5 font-medium text-emerald-700 dark:text-emerald-400">
                      BBR ON
                    </span>
                  )}
                  {sec?.reachable && (
                    <>
                      <span
                        className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium ${
                          sec.password_auth === "no"
                            ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
                            : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                        }`}
                      >
                        <Lock className="h-3 w-3" />
                        {sec.password_auth === "no" ? "Только SSH-ключ" : "Пароль SSH вкл"}
                      </span>
                      <span
                        className={`rounded-md px-2 py-0.5 font-medium ${
                          sec.ufw_status === "active"
                            ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
                            : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                        }`}
                      >
                        UFW: {sec.ufw_status}
                      </span>
                      <span className="rounded-md bg-zinc-100 px-2 py-0.5 font-mono text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                        SSH :{sec.ssh_ports.join(",") || "22"}
                      </span>
                    </>
                  )}
                </div>

                {/* Issues + 1-click Fix Buttons */}
                {srv.issues.length > 0 && (
                  <div className="space-y-2 pt-1">
                    {srv.issues.map((issue) => {
                      const actionKey = `${srv.server_id}:${issue.fix_action}`;
                      return (
                        <div
                          key={issue.id}
                          className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-xs ${
                            issue.severity === "fail"
                              ? "border-rose-500/35 bg-rose-500/8 text-rose-800 dark:text-rose-200"
                              : "border-amber-500/35 bg-amber-500/8 text-amber-800 dark:text-amber-200"
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 font-medium">
                              {issue.severity === "fail" ? (
                                <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-500" />
                              ) : (
                                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                              )}
                              <span>{issue.title}</span>
                            </div>
                            {issue.description && (
                              <p className="mt-0.5 text-[11px] opacity-85">{issue.description}</p>
                            )}
                          </div>
                          {issue.fix_action && (
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              onClick={() =>
                                setPendingFix({
                                  serverId: srv.server_id,
                                  serverName: srv.name,
                                  fixAction: issue.fix_action!,
                                  title: issue.fix_label || issue.title,
                                })
                              }
                              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-zinc-900 px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
                            >
                              <Wrench className="h-3 w-3" />
                              {busyAction === actionKey
                                ? "Исправляю..."
                                : issue.fix_label || "Исправить"}
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Expandable Details (Full Doctor + SSH Port) */}
              <div className="mt-4 border-t border-zinc-100 pt-3 dark:border-zinc-800">
                <button
                  type="button"
                  onClick={() => toggleExpand(srv.server_id)}
                  className="flex w-full items-center justify-between text-xs font-medium text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                >
                  <span>Подробные проверки Doctor и смена SSH-порта</span>
                  {expanded ? (
                    <ChevronUp className="h-4 w-4" />
                  ) : (
                    <ChevronDown className="h-4 w-4" />
                  )}
                </button>

                {expanded && (
                  <div className="mt-3 space-y-3">
                    {srv.doctor_checks.length > 0 && (
                      <div className="space-y-1.5">
                        {srv.doctor_checks.map((chk) => (
                          <div
                            key={chk.id}
                            className="flex items-start gap-2 rounded-lg bg-zinc-50 px-2.5 py-2 text-[11px] dark:bg-zinc-950/70"
                          >
                            {chk.status === "ok" ? (
                              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                            ) : chk.status === "warn" ? (
                              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
                            ) : (
                              <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-500" />
                            )}
                            <div className="min-w-0 flex-1">
                              <div className="font-medium text-zinc-800 dark:text-zinc-200">
                                {chk.title}
                              </div>
                              <div className="text-zinc-500 dark:text-zinc-400">
                                {chk.summary}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Safe SSH Port Changer */}
                    <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
                      <div className="flex items-center gap-1.5 text-xs font-medium text-zinc-800 dark:text-zinc-200">
                        <KeyRound className="h-3.5 w-3.5 text-indigo-500" />
                        Безопасная смена SSH-порта (с автооткатом)
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <input
                          type="number"
                          min={1024}
                          max={65535}
                          value={sshPortVal}
                          onChange={(e) =>
                            setSshPorts((prev) => ({
                              ...prev,
                              [srv.server_id]: e.target.value,
                            }))
                          }
                          className="w-24 rounded-lg border border-zinc-300 bg-white px-2.5 py-1.5 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                        />
                        <label className="flex items-center gap-1.5 text-[11px] text-zinc-600 dark:text-zinc-400">
                          <input
                            type="checkbox"
                            checked={keepOldPort}
                            onChange={(e) => setKeepOldPort(e.target.checked)}
                          />
                          Оставить старый порт как резерв
                        </label>
                        <button
                          type="button"
                          disabled={busyAction !== null}
                          onClick={() => requestChangeSshPort(srv)}
                          className="ml-auto rounded-lg border border-zinc-300 px-2.5 py-1.5 text-xs font-medium text-zinc-800 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
                        >
                          {busyAction === `${srv.server_id}:ssh-port`
                            ? "Проверяю..."
                            : "Изменить порт"}
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <ConfirmDialog
        open={Boolean(pendingFix)}
        title={`Выполнить «${pendingFix?.title ?? ""}» на ${pendingFix?.serverName ?? ""}?`}
        description="Операция изменяет настройки безопасности, firewall (UFW) или сервисы на удалённом VPS и может кратковременно прервать активные соединения."
        confirmLabel="Применить"
        danger={pendingFix?.fixAction === "harden_vps"}
        busy={busyAction !== null}
        onConfirm={() => {
          const item = pendingFix;
          setPendingFix(null);
          if (item) void handleFixIssue(item.serverId, item.fixAction);
        }}
        onCancel={() => setPendingFix(null)}
      />

      <ConfirmDialog
        open={Boolean(pendingSshPort)}
        title={`Сменить SSH-порт на ${pendingSshPort?.srv.name ?? ""} на ${pendingSshPort?.portNum ?? ""}?`}
        description={
          keepOldPort
            ? "Новый порт будет открыт в UFW и sshd_config с сохранением старого порта как резервного и автоматической проверкой подключения."
            : "Новый порт заменит текущий в sshd_config и UFW (без сохранения старого порта). При ошибке проверки сработает автооткат."
        }
        confirmLabel="Сменить SSH-порт"
        danger
        busy={busyAction !== null}
        onConfirm={() => {
          const item = pendingSshPort;
          setPendingSshPort(null);
          if (item) void handleChangeSshPort(item.srv, item.portNum);
        }}
        onCancel={() => setPendingSshPort(null)}
      />
    </div>
  );
}
