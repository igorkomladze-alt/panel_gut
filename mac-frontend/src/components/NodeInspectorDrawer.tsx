import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Cpu,
  HardDrive,
  MemoryStick,
  Network,
  Play,
  Plug,
  PlugZap,
  RefreshCw,
  RotateCw,
  ShieldCheck,
  Square,
  Wifi,
  WifiOff,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import {
  Badge,
  Button,
  ConfirmDialog,
  Drawer,
  MetricBar,
  Sparkline,
  useToast,
} from "./ui";
import type { FleetServerHealth, SystemMetrics } from "../types";

export interface NodeInspectorDrawerProps {
  server: FleetServerHealth | null;
  cpuHistory: number[];
  ramHistory: number[];
  rttHistory: number[];
  onClose: () => void;
  onOpenFullDashboard: (serverId: string) => void;
  onRefreshFleet: () => Promise<void>;
}

const SERVICE_LABELS: Record<string, string> = {
  xray: "Xray (VLESS)",
  hysteria2: "Hysteria2",
  amneziawg: "AmneziaWG",
  gateway: "Gateway (443)",
  adguard: "AdGuard DNS",
  warp: "Cloudflare WARP",
};

function formatUptime(sec: number): string {
  const days = Math.floor(sec / 86400);
  const hrs = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (days > 0) return `${days}д ${hrs}ч`;
  if (hrs > 0) return `${hrs}ч ${mins}м`;
  return `${mins}м`;
}

export function NodeInspectorDrawer({
  server,
  cpuHistory,
  ramHistory,
  rttHistory,
  onClose,
  onOpenFullDashboard,
  onRefreshFleet,
}: NodeInspectorDrawerProps) {
  const toast = useToast();
  const [metrics, setMetrics] = useState<SystemMetrics | null>(null);
  const [loadingMetrics, setLoadingMetrics] = useState(false);
  const [busySvc, setBusySvc] = useState<string | null>(null);
  const [busyTunnel, setBusyTunnel] = useState(false);
  const [confirmDisconnect, setConfirmDisconnect] = useState(false);

  const isConnected = server?.tunnel_state === "connected";

  const fetchMetrics = useCallback(async () => {
    if (!server || server.tunnel_state !== "connected") {
      setMetrics(null);
      return;
    }
    setLoadingMetrics(true);
    try {
      const m = await api.agentMetrics(server.server_id);
      setMetrics(m);
    } catch {
      setMetrics(null);
    } finally {
      setLoadingMetrics(false);
    }
  }, [server?.server_id, server?.tunnel_state]);

  useEffect(() => {
    void fetchMetrics();
  }, [fetchMetrics]);

  const handleServiceAction = async (
    serviceName: string,
    action: "restart" | "start" | "stop"
  ) => {
    if (!server) return;
    setBusySvc(`${serviceName}:${action}`);
    try {
      const res = await api.agentServiceAction(server.server_id, serviceName, action);
      toast.ok(res.message || `${SERVICE_LABELS[serviceName] || serviceName}: ${action}`);
      await onRefreshFleet();
      void fetchMetrics();
    } catch (err) {
      toast.err(
        err instanceof Error ? err.message : `Ошибка действия над ${serviceName}`
      );
    } finally {
      setBusySvc(null);
    }
  };

  const handleConnect = async () => {
    if (!server) return;
    setBusyTunnel(true);
    try {
      await api.connectServer(server.server_id);
      toast.ok(`SSH-туннель к ${server.name} подключён.`);
      await onRefreshFleet();
    } catch (err) {
      toast.err(
        err instanceof Error ? err.message : "Не удалось подключить SSH-туннель"
      );
    } finally {
      setBusyTunnel(false);
    }
  };

  const handleConfirmDisconnect = async () => {
    if (!server) return;
    setBusyTunnel(true);
    try {
      await api.disconnectServer(server.server_id);
      toast.info(
        `SSH-туннель управления к ${server.name} отключён. VPN на сервере продолжает работать.`
      );
      setConfirmDisconnect(false);
      await onRefreshFleet();
    } catch (err) {
      toast.err(
        err instanceof Error ? err.message : "Не удалось отключить SSH-туннель"
      );
    } finally {
      setBusyTunnel(false);
    }
  };

  const overallTone =
    server?.overall === "ok"
      ? "ok"
      : server?.overall === "warn"
        ? "warn"
        : server?.overall === "fail"
          ? "err"
          : "neutral";

  const overallLabel =
    server?.overall === "ok"
      ? "Работает"
      : server?.overall === "warn"
        ? "Внимание"
        : server?.overall === "fail"
          ? "Сбой"
          : "Офлайн";

  return (
    <>
      <Drawer
        open={server !== null}
        onClose={onClose}
        title={server?.name ?? ""}
        description={
          server
            ? `${server.domain || server.host || server.ssh_alias} · ssh ${server.ssh_alias}`
            : undefined
        }
        headerBadge={
          server ? (
            <Badge tone={overallTone} dot>
              {overallLabel}
            </Badge>
          ) : null
        }
        widthClass="max-w-[460px]"
        footer={
          server && (
            <div className="flex w-full items-center justify-between gap-2">
              {isConnected ? (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busyTunnel}
                  onClick={() => setConfirmDisconnect(true)}
                >
                  <Plug className="h-3.5 w-3.5" />
                  Отключить туннель
                </Button>
              ) : (
                <Button
                  variant="primary"
                  size="sm"
                  disabled={busyTunnel}
                  onClick={() => void handleConnect()}
                >
                  <PlugZap className="h-3.5 w-3.5" />
                  {busyTunnel ? "Подключаю..." : "Подключить туннель"}
                </Button>
              )}
              <Button
                variant="primary"
                size="sm"
                onClick={() => {
                  onClose();
                  onOpenFullDashboard(server.server_id);
                }}
              >
                Полная панель узла
                <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          )
        }
      >
        {server && (
          <div className="space-y-5">
            {/* Quick telemetry strip */}
            <div className="grid grid-cols-3 gap-2.5">
              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)] p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                  {server.from_mac?.tcp_443_ok ? (
                    <Wifi className="h-3.5 w-3.5 text-[var(--ok)]" />
                  ) : (
                    <WifiOff className="h-3.5 w-3.5 text-[var(--err)]" />
                  )}
                  Пинг 443
                </div>
                <div className="font-mono-tabular mt-1 text-base font-semibold text-[var(--text)]">
                  {server.from_mac?.tcp_443_rtt_ms != null
                    ? `${Math.round(server.from_mac.tcp_443_rtt_ms)} мс`
                    : "—"}
                </div>
              </div>

              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)] p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                  <Clock className="h-3.5 w-3.5 text-[var(--accent)]" />
                  Аптайм
                </div>
                <div className="font-mono-tabular mt-1 text-base font-semibold text-[var(--text)]">
                  {metrics ? formatUptime(metrics.uptime_seconds) : loadingMetrics ? "..." : "—"}
                </div>
              </div>

              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)] p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                  <Activity className="h-3.5 w-3.5 text-[var(--accent)]" />
                  Load Avg
                </div>
                <div className="font-mono-tabular mt-1 text-base font-semibold text-[var(--text)]">
                  {metrics?.load_avg?.[0] != null ? metrics.load_avg[0].toFixed(2) : "—"}
                </div>
              </div>
            </div>

            {/* Live Telemetry Sparklines & Resource Gauges */}
            <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)] p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-[var(--text)]">
                  Ресурсы узла в реальном времени
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void fetchMetrics()}
                  disabled={loadingMetrics || !isConnected}
                  className="h-7 px-2 text-xs"
                >
                  <RefreshCw
                    className={`h-3 w-3 ${loadingMetrics ? "animate-spin" : ""}`}
                  />
                  Обновить
                </Button>
              </div>

              <div className="grid grid-cols-2 gap-3 pt-1">
                <div className="rounded-lg border border-[var(--border)] bg-[var(--bg)]/55 p-2.5">
                  <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                    <span className="inline-flex items-center gap-1">
                      <Cpu className="h-3 w-3 text-[var(--accent)]" />
                      CPU
                    </span>
                    <span className="font-mono-tabular font-semibold text-[var(--text)]">
                      {server.cpu_percent !== null ? `${Math.round(server.cpu_percent)}%` : "—"}
                    </span>
                  </div>
                  <Sparkline
                    values={cpuHistory}
                    width={165}
                    height={34}
                    min={0}
                    max={100}
                    stroke="var(--accent)"
                    fill="var(--accent)"
                    className="mt-1.5 w-full"
                  />
                </div>

                <div className="rounded-lg border border-[var(--border)] bg-[var(--bg)]/55 p-2.5">
                  <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                    <span className="inline-flex items-center gap-1">
                      <MemoryStick className="h-3 w-3 text-[var(--ok)]" />
                      RAM
                    </span>
                    <span className="font-mono-tabular font-semibold text-[var(--text)]">
                      {server.ram_percent !== null ? `${Math.round(server.ram_percent)}%` : "—"}
                    </span>
                  </div>
                  <Sparkline
                    values={ramHistory}
                    width={165}
                    height={34}
                    min={0}
                    max={100}
                    stroke="var(--ok)"
                    fill="var(--ok)"
                    className="mt-1.5 w-full"
                  />
                </div>
              </div>

              <div className="space-y-2.5 pt-1">
                <MetricBar
                  value={server.ram_percent}
                  label={
                    metrics
                      ? `Память · ${formatBytes(metrics.memory.used_bytes)} / ${formatBytes(metrics.memory.total_bytes)}`
                      : "Память (RAM)"
                  }
                  icon={<MemoryStick className="h-3.5 w-3.5" />}
                  showValue
                  height="sm"
                />
                <MetricBar
                  value={server.disk_percent}
                  label={
                    metrics
                      ? `Диск · свободно ${formatBytes(metrics.disk.free_bytes)}`
                      : "Диск (SSD)"
                  }
                  icon={<HardDrive className="h-3.5 w-3.5" />}
                  showValue
                  height="sm"
                />
              </div>

              {metrics?.network && (
                <div className="flex items-center justify-between border-t border-[var(--border)] pt-2.5 text-xs text-[var(--text-muted)]">
                  <span className="inline-flex items-center gap-1.5">
                    <Network className="h-3.5 w-3.5" />
                    Сеть интерфейса
                  </span>
                  <span className="font-mono-tabular text-[var(--text-secondary)]">
                    ↑ {formatBytes(metrics.network.bytes_sent)} · ↓{" "}
                    {formatBytes(metrics.network.bytes_recv)}
                  </span>
                </div>
              )}

              {rttHistory.length >= 2 && (
                <div className="flex items-center justify-between border-t border-[var(--border)] pt-2.5 text-xs text-[var(--text-muted)]">
                  <span>Стабильность пинга 443</span>
                  <Sparkline
                    values={rttHistory}
                    width={110}
                    height={20}
                    stroke="var(--accent)"
                    fill="var(--accent)"
                  />
                </div>
              )}
            </div>

            {/* Services quick control (Variant C inspector power) */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold text-[var(--text)]">
                  Сервисы и быстрый перезапуск
                </h3>
                <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  {server.services.filter((s) => s.running).length} /{" "}
                  {server.services.length} активно
                </span>
              </div>

              {server.services.length === 0 ? (
                <div className="rounded-[var(--radius-md)] border border-dashed border-[var(--border-strong)] p-4 text-center text-xs text-[var(--text-muted)]">
                  {isConnected
                    ? "Нет данных по сервисам"
                    : "Подключите SSH-туннель для управления сервисами"}
                </div>
              ) : (
                <div className="divide-y divide-[var(--border)] overflow-hidden rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)]">
                  {server.services.map((svc) => {
                    const label = SERVICE_LABELS[svc.name] || svc.title || svc.name;
                    const dotClass = !svc.enabled
                      ? "bg-[var(--text-muted)]/50"
                      : svc.running
                        ? "bg-[var(--ok)] shadow-[0_0_8px_var(--ok)]"
                        : "bg-[var(--err)] shadow-[0_0_8px_var(--err)]";
                    const statusText = !svc.enabled
                      ? "Выкл"
                      : svc.running
                        ? "Работает"
                        : "Остановлен";
                    const isBusyRestart = busySvc === `${svc.name}:restart`;
                    const isBusyToggle =
                      busySvc === `${svc.name}:start` ||
                      busySvc === `${svc.name}:stop`;

                    return (
                      <div
                        key={svc.name}
                        className="flex items-center justify-between gap-2 px-3.5 py-2.5"
                      >
                        <div className="flex min-w-0 items-center gap-2.5">
                          <span className={`h-2 w-2 shrink-0 rounded-full ${dotClass}`} />
                          <div className="min-w-0">
                            <div className="truncate text-[13px] font-medium text-[var(--text)]">
                              {label}
                            </div>
                            <div className="text-[11px] text-[var(--text-muted)]">
                              {statusText}
                            </div>
                          </div>
                        </div>

                        {isConnected && (
                          <div className="flex shrink-0 items-center gap-1">
                            {svc.enabled && (
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7"
                                title={`Перезапустить ${label}`}
                                aria-label={`Перезапустить ${label}`}
                                disabled={busySvc !== null}
                                onClick={() =>
                                  void handleServiceAction(svc.name, "restart")
                                }
                              >
                                <RotateCw
                                  className={`h-3.5 w-3.5 ${isBusyRestart ? "animate-spin text-[var(--accent)]" : ""}`}
                                />
                              </Button>
                            )}
                            {svc.enabled && (
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7"
                                title={
                                  svc.running
                                    ? `Остановить ${label}`
                                    : `Запустить ${label}`
                                }
                                aria-label={
                                  svc.running
                                    ? `Остановить ${label}`
                                    : `Запустить ${label}`
                                }
                                disabled={busySvc !== null}
                                onClick={() =>
                                  void handleServiceAction(
                                    svc.name,
                                    svc.running ? "stop" : "start"
                                  )
                                }
                              >
                                {svc.running ? (
                                  <Square
                                    className={`h-3 w-3 ${isBusyToggle ? "animate-pulse" : ""}`}
                                  />
                                ) : (
                                  <Play
                                    className={`h-3.5 w-3.5 text-[var(--ok)] ${isBusyToggle ? "animate-pulse" : ""}`}
                                  />
                                )}
                              </Button>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Active issues & Stack specs */}
            {server.issues.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-xs font-semibold text-[var(--text)]">
                  Замечания диагностики ({server.issues.length})
                </h3>
                <div className="space-y-2">
                  {server.issues.map((issue) => (
                    <div
                      key={issue.id}
                      className={`rounded-[var(--radius-md)] border p-3 text-xs ${
                        issue.severity === "fail"
                          ? "border-[var(--err-border)] bg-[var(--err-soft)] text-[var(--err)]"
                          : "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]"
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold">
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                        {issue.title}
                      </div>
                      {issue.description && (
                        <p className="mt-1 opacity-90">{issue.description}</p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Technical profile */}
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)] p-3.5">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[var(--text)]">
                <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent)]" />
                Профиль защиты и транспорта
              </div>
              <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
                <dt className="text-[var(--text-muted)]">Маскировка TLS</dt>
                <dd className="font-mono-tabular text-right text-[var(--text)]">
                  {server.self_steal_active ? "Self-Steal OK" : "Стандартная"}
                </dd>
                <dt className="text-[var(--text-muted)]">Ускорение TCP</dt>
                <dd className="font-mono-tabular text-right text-[var(--text)]">
                  {server.bbr_enabled ? `BBR (${server.bbr_current || "on"})` : "Выкл"}
                </dd>
                {server.utls_fingerprint && (
                  <>
                    <dt className="text-[var(--text-muted)]">uTLS отпечаток</dt>
                    <dd className="font-mono-tabular text-right text-[var(--text)]">
                      {server.utls_fingerprint}
                    </dd>
                  </>
                )}
                <dt className="text-[var(--text-muted)]">Проверки Doctor</dt>
                <dd className="font-mono-tabular flex items-center justify-end gap-1 text-[var(--text)]">
                  {server.issues.length === 0 ? (
                    <>
                      <CheckCircle2 className="h-3.5 w-3.5 text-[var(--ok)]" />
                      Без ошибок
                    </>
                  ) : (
                    `${server.issues.length} замеч.`
                  )}
                </dd>
              </dl>
            </div>
          </div>
        )}
      </Drawer>

      <ConfirmDialog
        open={confirmDisconnect}
        title="Отключить SSH-туннель управления?"
        description={`Панель временно перестанет получать метрики от ${server?.name ?? "узла"}.\n\nVPN-сервисы и подключения клиентов на самом VPS продолжат работать без перерыва.`}
        confirmLabel="Отключить туннель"
        danger={false}
        busy={busyTunnel}
        onConfirm={() => void handleConfirmDisconnect()}
        onCancel={() => setConfirmDisconnect(false)}
      />
    </>
  );
}
