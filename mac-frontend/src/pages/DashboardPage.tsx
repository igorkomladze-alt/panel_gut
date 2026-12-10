import { useCallback, useEffect, useRef, useState } from "react";
import QRCode from "qrcode";
import {
  Check,
  ChevronDown,
  Copy,
  Cpu,
  Download,
  Gauge,
  Globe,
  HardDrive,
  MemoryStick,
  MoreHorizontal,
  Network,
  Pencil,
  Plug,
  PlugZap,
  RefreshCw,
  Rocket,
  RotateCw,
  Server,
  SlidersHorizontal,
  Users,
  Wand2,
  Wrench,
  X,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  MetricBar,
  PageHeader,
  Skeleton,
  metricTone,
  useToast,
} from "../components/ui";
import type {
  BbrStatus,
  ServerDecoyState,
  ServerItem,
  ServiceStatus,
  SystemMetrics,
} from "../types";

interface DashboardPageProps {
  server: ServerItem | null;
  servers: ServerItem[];
  advancedMode: boolean;
  onSelectServer: (id: string) => void;
  onRefreshServers: () => Promise<void>;
  onOpenAddServer: () => void;
  onOpenEditServer: () => void;
  onOpenBootstrap: () => void;
}

const INPUT_CLASS =
  "h-10 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] px-3 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] transition-colors focus:border-[var(--accent)]";

const COMPACT_SELECT_CLASS =
  "h-8 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg)] px-2 font-mono text-xs text-[var(--text)]";

function metricValueColor(percent: number | null): string {
  const tone = metricTone(percent);
  if (tone === "err") return "text-[var(--err)]";
  if (tone === "warn") return "text-[var(--warn)]";
  return "text-[var(--text)]";
}

const METRICS_REFRESH_MS = 5000;

function formatCheckTime(value: number | string | null | undefined): string {
  if (!value) return "ещё не проверялось";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "ещё не проверялось";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatUpdatedAgo(updatedAt: number | null, now: number): string {
  if (!updatedAt) return "";
  const diffSec = Math.max(0, Math.floor((now - updatedAt) / 1000));
  if (diffSec < 5) return "только что";
  if (diffSec < 60) return `${diffSec} с назад`;
  const mins = Math.floor(diffSec / 60);
  return `${mins} мин назад`;
}

export function DashboardPage({
  server,
  servers,
  advancedMode,
  onSelectServer,
  onRefreshServers,
  onOpenAddServer,
  onOpenEditServer,
  onOpenBootstrap,
}: DashboardPageProps) {
  const toast = useToast();
  const [metrics, setMetrics] = useState<SystemMetrics | null>(null);
  const [services, setServices] = useState<ServiceStatus[]>([]);
  const [bbr, setBbr] = useState<BbrStatus | null>(null);
  const [decoy, setDecoy] = useState<ServerDecoyState | null>(null);
  const [decoyTemplate, setDecoyTemplate] = useState<string>("random");
  const [customDecoyHtml, setCustomDecoyHtml] = useState<string>("");
  const [showCustomDecoy, setShowCustomDecoy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [confirmAction, setConfirmAction] = useState<{
    title: string;
    description: string;
    confirmLabel: string;
    danger?: boolean;
    run: () => Promise<void>;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [domainInput, setDomainInput] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number | null>(null);
  const [sshObservedAt, setSshObservedAt] = useState<number | null>(null);
  const [nowTs, setNowTs] = useState(() => Date.now());
  const [quickModal, setQuickModal] = useState<{
    title: string;
    subtitle: string;
    content: string;
    filename?: string;
    qrDataUrl?: string;
  } | null>(null);
  const [quickCopied, setQuickCopied] = useState(false);

  const menuRef = useRef<HTMLDivElement | null>(null);
  const isConnected = server?.tunnel?.state === "connected";

  useEffect(() => {
    setDomainInput(server?.domain ?? "");
    setMenuOpen(false);
  }, [server?.id, server?.domain]);

  useEffect(() => {
    setSshObservedAt(Date.now());
  }, [server?.id, server?.tunnel?.state]);

  useEffect(() => {
    setMetrics(null);
    setServices([]);
    setBbr(null);
    setDecoy(null);
    setError(null);
    setLastUpdatedAt(null);
  }, [server?.id]);

  useEffect(() => {
    if (!menuOpen) return;
    const onMouseDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  useEffect(() => {
    if (!lastUpdatedAt) return;
    const timer = window.setInterval(() => setNowTs(Date.now()), 5000);
    return () => window.clearInterval(timer);
  }, [lastUpdatedAt]);

  const loadSeqRef = useRef(0);
  const activeServerIdRef = useRef<string | null>(server?.id ?? null);
  activeServerIdRef.current = server?.id ?? null;

  const loadAgentData = useCallback(async () => {
    const reqId = ++loadSeqRef.current;
    const targetServerId = server?.id ?? null;
    if (!server || server.tunnel?.state !== "connected") {
      setMetrics(null);
      setServices([]);
      setBbr(null);
      setDecoy(null);
      setLastUpdatedAt(null);
      setRefreshing(false);
      return;
    }
    setError(null);
    setRefreshing(true);
    try {
      const [m, s, b, d] = await Promise.all([
        api.agentMetrics(server.id),
        api.agentServices(server.id),
        api.getServerBbr(server.id).catch(() => null),
        api.getServerDecoy(server.id).catch(() => null),
      ]);
      if (loadSeqRef.current !== reqId || activeServerIdRef.current !== targetServerId) {
        return;
      }
      setMetrics(m);
      setServices(s);
      setBbr(b);
      setDecoy(d);
      setLastUpdatedAt(Date.now());
      setNowTs(Date.now());
      if (d) {
        setDecoyTemplate(d.current_template);
      }
    } catch (err) {
      if (loadSeqRef.current !== reqId || activeServerIdRef.current !== targetServerId) {
        return;
      }
      const msg = err instanceof Error ? err.message : "Ошибка опроса vps-agent";
      setError(msg);
    } finally {
      if (loadSeqRef.current === reqId) {
        setRefreshing(false);
      }
    }
  }, [server]);

  useEffect(() => {
    setMetrics(null);
    setServices([]);
    setBbr(null);
    setDecoy(null);
    setLastUpdatedAt(null);
    setError(null);
  }, [server?.id]);

  useEffect(() => {
    void loadAgentData();
  }, [loadAgentData]);

  useEffect(() => {
    const serverId = server?.id;
    if (!serverId || server.tunnel?.state !== "connected") return;
    let cancelled = false;
    let inFlight = false;
    const timer = window.setInterval(() => {
      if (inFlight || cancelled) return;
      inFlight = true;
      void api
        .agentMetrics(serverId)
        .then((next) => {
          if (cancelled || activeServerIdRef.current !== serverId) return;
          setMetrics(next);
          const stamp = Date.now();
          setLastUpdatedAt(stamp);
          setNowTs(stamp);
        })
        .catch(() => {
          // Keep the last numbers. The manual refresh reports a failed poll.
        })
        .finally(() => {
          inFlight = false;
        });
    }, METRICS_REFRESH_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [server?.id, server?.tunnel?.state]);

  if (!server) {
    return (
      <div className="flex min-h-[70vh] items-center justify-center">
        <EmptyState
          icon={<Server className="h-5 w-5" />}
          title="Добро пожаловать в GutPanel"
          description="Добавьте VPS из ~/.ssh/config, откройте локальный SSH-туннель и управляйте стеком Gateway, Xray и Hysteria2 без публичной админки."
          action={
            <Button variant="primary" onClick={onOpenAddServer}>
              Добавить первый VPS
            </Button>
          }
          className="max-w-lg"
        />
      </div>
    );
  }

  const handleToggleTunnel = async () => {
    setBusy(true);
    setError(null);
    try {
      if (isConnected) {
        await api.disconnectServer(server.id);
        toast.info(`Туннель к «${server.name}» отключён.`);
      } else {
        const st = await api.connectServer(server.id);
        if (st.state === "error") {
          const msg = st.last_error ?? "Не удалось открыть SSH-туннель";
          setError(msg);
          toast.err(msg);
        } else {
          toast.ok(`Туннель к «${server.name}» активен.`);
        }
      }
      await onRefreshServers();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка SSH-туннеля";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(false);
    }
  };

  const handleDeployStack = async () => {
    setActionBusy("stack:deploy");
    setError(null);
    try {
      const res = await api.deployServerStack(server.id);
      toast.ok(res.message);
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка развёртывания стека";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleSyncClients = async () => {
    setActionBusy("stack:sync");
    setError(null);
    try {
      const res = await api.syncServerClients(server.id);
      toast.ok(`Синхронизировано клиентов: ${res.synced} (активных: ${res.active})`);
      if (res.warnings && res.warnings.length > 0) {
        toast.warn(res.warnings.join("; "));
      }
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка синхронизации клиентов";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleIssueTls = async () => {
    if (!server || !domainInput.trim()) return;
    setActionBusy("tls:issue");
    setError(null);
    try {
      const res = await api.issueServerTls(server.id, domainInput.trim());
      toast.ok(`${res.message} (опубликовано подписок: ${res.published_subscriptions})`);
      await onRefreshServers();
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка выпуска Let's Encrypt TLS";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleEnableBbr = async () => {
    if (!server) return;
    setActionBusy("bbr:enable");
    setError(null);
    try {
      const res = await api.enableServerBbr(server.id);
      setBbr(res);
      toast.ok(`TCP BBR включён: ${res.current} (${res.default_qdisc})`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось включить BBR";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleDisableBbr = async () => {
    if (!server) return;
    setActionBusy("bbr:disable");
    setError(null);
    try {
      const res = await api.disableServerBbr(server.id);
      setBbr(res);
      toast.info(`TCP BBR выключен: ${res.current} (${res.default_qdisc})`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось выключить BBR";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleToggleOptionalService = async (svc: ServiceStatus) => {
    if (!server) return;
    const nextEnabled = !svc.enabled;
    const confirmed = window.confirm(
      nextEnabled
        ? `Включить «${svc.title}» на сервере «${server.name}» и переразвернуть стек? Активные соединения могут кратковременно прерваться.`
        : `Отключить «${svc.title}» на сервере «${server.name}» и переразвернуть стек?`
    );
    if (!confirmed) return;
    setActionBusy(`${svc.name}:toggle`);
    setError(null);
    try {
      await api.toggleServerService(server.id, svc.name, nextEnabled);
      await api.deployServerStack(server.id);
      toast.ok(
        nextEnabled
          ? `Сервис «${svc.title}» включён и применён в стеке.`
          : `Сервис «${svc.title}» отключён и выключен в стеке.`
      );
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось переключить сервис";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleOpenQuickConfig = async () => {
    if (!server) return;
    setError(null);
    try {
      const clients = await api.listClients();
      const activeClients = clients.filter((c) => c.status === "active");
      const target = activeClients[0] ?? clients[0];
      if (!target) {
        const msg = "Сначала создайте клиента на вкладке «Клиенты и доступы».";
        setError(msg);
        toast.warn(msg);
        return;
      }
      if (clients.length > 1) {
        toast.info(
          `Показан AmneziaWG для клиента «${target.name}». Других клиентов выберите во вкладке «Доступы».`
        );
      }
      const res = await api.clientAmneziaWG(target.id, server.id);
      let qrDataUrl = "";
      try {
        qrDataUrl = await QRCode.toDataURL(res.conf, {
          width: 320,
          margin: 2,
          errorCorrectionLevel: "L",
        });
      } catch {
        qrDataUrl = "";
      }
      setQuickModal({
        title: `AmneziaWG · ${res.client_name}`,
        subtitle: `${res.filename} (${res.awg_ip}) — отсканируйте QR в AmneziaWG на телефоне или скачайте .conf для Keenetic`,
        content: res.conf,
        filename: res.filename,
        qrDataUrl,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось получить клиентский конфиг";
      setError(msg);
      toast.err(msg);
    }
  };

  const handleToggleHttpsProxy = async (currentlyEnabled: boolean) => {
    setActionBusy("toggle:https_proxy");
    setError(null);
    try {
      await api.toggleServerService(server.id, "https_proxy", !currentlyEnabled);
      await api.agentServiceAction(server.id, "xray", "restart").catch(() => null);
      toast.ok(
        !currentlyEnabled
          ? "HTTPS-прокси в Xray (:18443) включён и применён."
          : "HTTPS-прокси в Xray отключён."
      );
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось переключить HTTPS-прокси";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleChangeUtls = async (fp: string) => {
    const validFp = fp === "chrome" || fp === "safari" || fp === "firefox" ? fp : "firefox";
    setActionBusy("stealth:utls");
    setError(null);
    try {
      const res = await api.applyStealthTuning(server.id, { utls_fingerprint: validFp });
      toast.ok(
        `uTLS fingerprint обновлён на ${res.utls_fingerprint} (подписок обновлено: ${res.published_subscriptions}).`
      );
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось обновить uTLS";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleToggleBlockRu = async (currentEnabled: boolean) => {
    setActionBusy("stealth:block_ru");
    setError(null);
    try {
      const res = await api.applyStealthTuning(server.id, { block_ru_traffic: !currentEnabled });
      toast.ok(
        res.block_ru_traffic
          ? "Блокировка РФ-трафика (geoip:ru) на сервере включена."
          : "Блокировка РФ-трафика (geoip:ru) на сервере отключена."
      );
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось обновить блокировку РФ-трафика";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleChangeAwgVersion = async (ver: string) => {
    const nextVer: "3.1" | "1.5" = ver === "1.5" ? "1.5" : "3.1";
    setActionBusy("stealth:awg_ver");
    setError(null);
    try {
      const res = await api.applyStealthTuning(server.id, { awg_protocol_version: nextVer });
      toast.ok(
        `Версия AmneziaWG переключена на ${res.awg_protocol_version}. Выдайте клиентам обновлённые .conf / QR.`
      );
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось переключить версию AmneziaWG";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleApplyPortHopping = async (rangeStr: string) => {
    setActionBusy("stealth:hy2_hop");
    setError(null);
    try {
      const res = await api.applyStealthTuning(server.id, {
        hysteria2_port_hopping: rangeStr.trim(),
      });
      toast.ok(
        res.hysteria2_port_hopping
          ? `Port Hopping Hysteria2: ${res.hysteria2_port_hopping} (${res.hysteria2_port_hopping_active ? "активен" : "правило не применено"}).`
          : "Port Hopping Hysteria2 отключён."
      );
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось обновить Port Hopping";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleApplyDecoy = async () => {
    setActionBusy("decoy:apply");
    setError(null);
    try {
      const res = await api.applyServerDecoy(
        server.id,
        decoyTemplate,
        decoyTemplate === "custom" ? customDecoyHtml : ""
      );
      toast.ok(res.message);
      setShowCustomDecoy(false);
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось обновить сайт-заглушку";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const handleServiceAction = async (
    serviceName: string,
    action: "apply" | "start" | "restart"
  ) => {
    setActionBusy(`${serviceName}:${action}`);
    setError(null);
    try {
      const res = await api.agentServiceAction(server.id, serviceName, action);
      toast.ok(res.message);
      await loadAgentData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось выполнить действие";
      setError(msg);
      toast.err(msg);
    } finally {
      setActionBusy(null);
    }
  };

  const updatedAgo = formatUpdatedAgo(lastUpdatedAt, nowTs);
  const initialLoading = isConnected && refreshing && !metrics;
  const fleetPreview = servers.slice(0, 5);

  return (
    <div className="space-y-6">
      {fleetPreview.length > 1 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="mr-1 text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
            Флот ({servers.length})
          </span>
          {fleetPreview.map((srv) => {
            const active = srv.id === server.id;
            const st = srv.tunnel?.state;
            const dotClass =
              st === "connected"
                ? "bg-[var(--accent)]"
                : st === "connecting"
                  ? "bg-[var(--warn)] animate-pulse"
                  : st === "error"
                    ? "bg-[var(--err)]"
                    : "bg-[var(--text-muted)]/50";
            return (
              <button
                key={srv.id}
                type="button"
                onClick={() => onSelectServer(srv.id)}
                className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                  active
                    ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
                    : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text)]"
                }`}
              >
                <span className={`h-2 w-2 rounded-full ${dotClass}`} />
                <span>{srv.name}</span>
                {srv.domain && (
                  <span className="font-mono text-[11px] text-[var(--text-muted)]">
                    {srv.domain}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}

      <PageHeader
        title={server.name}
        badge={
          <Badge tone={isConnected ? "accent" : "neutral"} dot>
            {isConnected ? "Туннель активен" : "Отключён"}
          </Badge>
        }
        meta={
          <>
            ssh {server.ssh_alias}
            {server.host ? ` · ${server.host}` : ""}
            {server.domain ? ` · ${server.domain}` : ""}
            {isConnected && server.tunnel?.local_port
              ? ` · 127.0.0.1:${server.tunnel.local_port} → :${server.agent_port}`
              : ""}
          </>
        }
        actions={
          <>
            {isConnected && (
              <Button
                variant="ghost"
                size="icon"
                disabled={refreshing}
                onClick={() => void loadAgentData()}
                title="Обновить метрики и сервисы"
                aria-label="Обновить метрики и сервисы"
              >
                <RefreshCw
                  className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`}
                />
              </Button>
            )}

            <div className="relative" ref={menuRef}>
              <Button
                variant="secondary"
                size="icon"
                onClick={() => setMenuOpen((v) => !v)}
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                aria-label="Действия сервера"
                title="Дополнительные действия"
              >
                <MoreHorizontal className="h-4 w-4" />
              </Button>

              {menuOpen && (
                <div
                  role="menu"
                  className="absolute right-0 z-30 mt-2 w-56 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface-elevated)] p-1.5 shadow-[var(--shadow-popover)]"
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenEditServer();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-left text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--surface-hover)]"
                  >
                    <Pencil className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                    Изменить сервер / IP
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenBootstrap();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-left text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--surface-hover)]"
                  >
                    <Wand2 className="h-3.5 w-3.5 text-[var(--accent)]" />
                    Авто-настройка VPS
                  </button>
                  {isConnected && (
                    <>
                      <div className="my-1 border-t border-[var(--border)]" />
                      <button
                        type="button"
                        role="menuitem"
                        disabled={actionBusy !== null}
                        onClick={() => {
                          setMenuOpen(false);
                          setConfirmAction({
                            title: `Развернуть VPN-стек на ${server.name}?`,
                            description:
                              "Все контейнеры стека будут пересобраны и перезапущены. Активные клиентские соединения кратковременно прервутся.",
                            confirmLabel: "Развернуть стек",
                            run: handleDeployStack,
                          });
                        }}
                        className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-left text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--surface-hover)] disabled:opacity-45"
                      >
                        <Rocket className="h-3.5 w-3.5 text-[var(--ok)]" />
                        Развернуть стек
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        disabled={actionBusy !== null}
                        onClick={() => {
                          setMenuOpen(false);
                          void handleSyncClients();
                        }}
                        className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-left text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--surface-hover)] disabled:opacity-45"
                      >
                        <Users className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                        Синхронизировать клиентов
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>

            <Button
              variant={isConnected ? "secondary" : "primary"}
              disabled={busy}
              onClick={handleToggleTunnel}
            >
              {isConnected ? (
                <Plug className="h-4 w-4" />
              ) : (
                <PlugZap className="h-4 w-4" />
              )}
              {busy
                ? isConnected
                  ? "Отключаю..."
                  : "Подключаю..."
                : isConnected
                  ? "Отключить"
                  : "Подключиться"}
            </Button>
          </>
        }
      />

      <ol className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {(
          [
            {
              title: "SSH",
              status:
                server.tunnel?.state === "connected"
                  ? "туннель открыт"
                  : server.tunnel?.state === "connecting"
                    ? "подключение"
                    : server.tunnel?.state === "error"
                      ? "ошибка"
                      : "нет туннеля",
              tone:
                server.tunnel?.state === "connected"
                  ? "ok"
                  : server.tunnel?.state === "error"
                    ? "err"
                    : server.tunnel?.state === "connecting"
                      ? "warn"
                      : "neutral",
              time: formatCheckTime(sshObservedAt),
            },
            {
              title: "Агент",
              status: !isConnected
                ? "ждёт SSH"
                : error && !metrics
                  ? "не ответил"
                  : metrics
                    ? "ответил"
                    : "проверяю",
              tone: !isConnected
                ? "neutral"
                : error && !metrics
                  ? "err"
                  : metrics
                    ? "ok"
                    : "warn",
              time: formatCheckTime(isConnected ? lastUpdatedAt : null),
            },
            {
              title: "Сервисы",
              status: !isConnected
                ? "ждёт SSH"
                : services.length === 0
                  ? "нет данных"
                  : services.some((item) => item.enabled && !item.running)
                    ? "есть остановленные"
                    : "включённые запущены",
              tone: !isConnected || services.length === 0
                ? "neutral"
                : services.some((item) => item.enabled && !item.running)
                  ? "warn"
                  : "ok",
              time: formatCheckTime(isConnected && services.length > 0 ? lastUpdatedAt : null),
            },
            {
              title: "Подписки",
              status: server.client_sync?.last_error
                ? "ошибка применения"
                : server.client_sync?.needs_sync
                  ? "ожидает применения"
                  : server.client_sync
                    ? "каталог применён"
                    : "нет данных",
              tone: server.client_sync?.last_error
                ? "err"
                : server.client_sync?.needs_sync
                  ? "warn"
                  : server.client_sync
                    ? "ok"
                    : "neutral",
              time: formatCheckTime(server.client_sync?.last_synced_at),
            },
          ] as const
        ).map((stage) => (
          <li
            key={stage.title}
            className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5"
          >
            <div className="text-[11px] font-semibold tracking-wide text-[var(--text-muted)] uppercase">
              {stage.title}
            </div>
            <Badge tone={stage.tone} dot className="mt-1.5">
              {stage.status}
            </Badge>
            <div className="mt-1.5 font-mono-tabular text-[11px] text-[var(--text-muted)]">
              {stage.time}
            </div>
          </li>
        ))}
      </ol>

      {error && (
        <div className="flex items-start justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--err-border)] bg-[var(--err-soft)] px-4 py-3 text-[13px] text-[var(--err)]">
          <span>{error}</span>
          <button
            type="button"
            aria-label="Скрыть ошибку"
            onClick={() => setError(null)}
            className="rounded p-0.5 opacity-75 hover:opacity-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {!isConnected ? (
        <EmptyState
          icon={<PlugZap className="h-5 w-5" />}
          title="SSH-туннель закрыт"
          description="Нажмите «Подключиться», чтобы поднять локальный SSH-туннель к vps-agent и загрузить метрики CPU, RAM, диска и статус сервисов."
          action={
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button variant="primary" disabled={busy} onClick={handleToggleTunnel}>
                <PlugZap className="h-4 w-4" />
                {busy ? "Подключаю..." : "Подключиться"}
              </Button>
              <Button variant="secondary" onClick={onOpenBootstrap}>
                <Wand2 className="h-4 w-4" />
                Авто-настройка VPS
              </Button>
            </div>
          }
        />
      ) : (
        <>
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
                Ресурсы сервера
              </h2>
              {updatedAgo && (
                <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
                  метрики · {updatedAgo}
                </span>
              )}
            </div>

            {initialLoading ? (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                {[0, 1, 2, 3].map((i) => (
                  <Card key={i} padding="md" className="space-y-3">
                    <div className="flex items-center justify-between">
                      <Skeleton className="h-4 w-20" />
                      <Skeleton className="h-4 w-4 rounded-full" />
                    </div>
                    <Skeleton className="h-8 w-24" />
                    <Skeleton className="h-2 w-full rounded-full" />
                    <Skeleton className="h-3.5 w-36" />
                  </Card>
                ))}
              </div>
            ) : (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <Card padding="md" className="flex flex-col justify-between gap-3">
                <div className="flex items-center justify-between text-[13px] font-medium text-[var(--text-muted)]">
                  <span>CPU</span>
                  <Cpu className="h-4 w-4" />
                </div>
                <div className="space-y-2.5">
                  <div
                    className={`font-mono-tabular text-3xl font-semibold leading-none ${metricValueColor(
                      metrics ? metrics.cpu_percent : null
                    )}`}
                  >
                    {metrics ? `${metrics.cpu_percent.toFixed(1)}%` : "—"}
                  </div>
                  <MetricBar value={metrics ? metrics.cpu_percent : null} height="md" />
                </div>
                <div className="font-mono-tabular text-[13px] text-[var(--text-muted)]">
                  {metrics
                    ? `${metrics.cpu_count} vCPU · LA ${metrics.load_avg.join(" / ")}`
                    : "Ожидание..."}
                </div>
              </Card>

              <Card padding="md" className="flex flex-col justify-between gap-3">
                <div className="flex items-center justify-between text-[13px] font-medium text-[var(--text-muted)]">
                  <span>Память (RAM)</span>
                  <MemoryStick className="h-4 w-4" />
                </div>
                <div className="space-y-2.5">
                  <div
                    className={`font-mono-tabular text-3xl font-semibold leading-none ${metricValueColor(
                      metrics ? metrics.memory.percent : null
                    )}`}
                  >
                    {metrics ? `${metrics.memory.percent.toFixed(0)}%` : "—"}
                  </div>
                  <MetricBar value={metrics ? metrics.memory.percent : null} height="md" />
                </div>
                <div className="font-mono-tabular text-[13px] text-[var(--text-muted)]">
                  {metrics
                    ? `${formatBytes(metrics.memory.used_bytes)} / ${formatBytes(metrics.memory.total_bytes)}`
                    : "Ожидание..."}
                </div>
              </Card>

              <Card padding="md" className="flex flex-col justify-between gap-3">
                <div className="flex items-center justify-between text-[13px] font-medium text-[var(--text-muted)]">
                  <span>Диск</span>
                  <HardDrive className="h-4 w-4" />
                </div>
                <div className="space-y-2.5">
                  <div
                    className={`font-mono-tabular text-3xl font-semibold leading-none ${metricValueColor(
                      metrics ? metrics.disk.percent : null
                    )}`}
                  >
                    {metrics ? `${metrics.disk.percent.toFixed(0)}%` : "—"}
                  </div>
                  <MetricBar value={metrics ? metrics.disk.percent : null} height="md" />
                </div>
                <div className="font-mono-tabular text-[13px] text-[var(--text-muted)]">
                  {metrics
                    ? `Свободно ${formatBytes(metrics.disk.free_bytes)} из ${formatBytes(metrics.disk.total_bytes)}`
                    : "Ожидание..."}
                </div>
              </Card>

              <Card padding="md" className="flex flex-col justify-between gap-3">
                <div className="flex items-center justify-between text-[13px] font-medium text-[var(--text-muted)]">
                  <span>Трафик (с загрузки)</span>
                  <Network className="h-4 w-4" />
                </div>
                <div className="space-y-1">
                  <div className="font-mono-tabular text-xl font-semibold leading-tight text-[var(--text)]">
                    {metrics ? `↑ ${formatBytes(metrics.network.bytes_sent)}` : "—"}
                  </div>
                  <div className="font-mono-tabular text-base font-medium text-[var(--text-secondary)]">
                    {metrics ? `↓ ${formatBytes(metrics.network.bytes_recv)}` : "Ожидание..."}
                  </div>
                </div>
                <div className="font-mono-tabular text-[13px] text-[var(--text-muted)]">
                  {metrics
                    ? `Uptime ${Math.floor(metrics.uptime_seconds / 3600)} ч`
                    : "—"}
                </div>
              </Card>
            </div>
            )}
          </section>

          <section className="space-y-3">
            <h2 className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              Сеть, TLS и маскировка
            </h2>

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
              <Card
                padding="sm"
                className="flex flex-wrap items-center justify-between gap-3 xl:col-span-2"
              >
                <div className="min-w-44 flex-1">
                  <div className="text-sm font-medium text-[var(--text)]">
                    Домен и авто-SSL (Let&apos;s Encrypt)
                  </div>
                  <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                    A-запись на VPS для TLS и HTTPS-подписок{" "}
                    <code className="font-mono text-[var(--text-secondary)]">
                      /sub/&lt;token&gt;
                    </code>
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    value={domainInput}
                    onChange={(e) => setDomainInput(e.target.value)}
                    placeholder="ru.example.org"
                    className={`${INPUT_CLASS} w-48 font-mono`}
                  />
                  <Button
                    variant="secondary"
                    size="md"
                    disabled={actionBusy !== null || !domainInput.trim()}
                    onClick={() =>
                      setConfirmAction({
                        title: `Выпустить SSL-сертификат для ${domainInput.trim()}?`,
                        description:
                          "Агент обновит конфигурацию шлюза, выпустит сертификат Let's Encrypt и пересоберёт стек. Активные клиентские соединения кратковременно прервутся.",
                        confirmLabel: "Выпустить SSL",
                        run: handleIssueTls,
                      })
                    }
                  >
                    {actionBusy === "tls:issue" ? "Выпускаю..." : "Выпустить SSL"}
                  </Button>
                </div>
              </Card>

              <Card padding="sm" className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 text-sm font-medium text-[var(--text)]">
                    <Gauge className="h-4 w-4 text-[var(--text-muted)]" />
                    TCP BBR
                  </div>
                  <p className="font-mono-tabular mt-0.5 truncate text-xs text-[var(--text-muted)]">
                    {bbr ? `${bbr.current} (${bbr.default_qdisc})` : "проверка..."}
                  </p>
                </div>
                {bbr?.enabled ? (
                  <div className="flex shrink-0 items-center gap-2">
                    <Badge tone="ok" dot>
                      ON
                    </Badge>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={actionBusy !== null}
                      onClick={() => void handleDisableBbr()}
                    >
                      {actionBusy === "bbr:disable" ? "..." : "Выкл"}
                    </Button>
                  </div>
                ) : (
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={actionBusy !== null}
                    onClick={() => void handleEnableBbr()}
                  >
                    {actionBusy === "bbr:enable" ? "..." : "Включить"}
                  </Button>
                )}
              </Card>
            </div>

            {decoy && (
              <Card padding="sm">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-48 flex-1">
                    <div className="flex items-center gap-1.5 text-sm font-medium text-[var(--text)]">
                      <Globe className="h-4 w-4 text-[var(--accent)]" />
                      Сайт-заглушка (маскировка домена)
                    </div>
                    <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                      Активен шаблон:{" "}
                      <span className="font-mono text-[var(--text-secondary)]">
                        {decoy.resolved_template}
                      </span>
                      . Разные заглушки на разных VPS снижают риск корреляции.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      value={decoyTemplate}
                      onChange={(e) => {
                        setDecoyTemplate(e.target.value);
                        setShowCustomDecoy(e.target.value === "custom");
                      }}
                      className={INPUT_CLASS}
                    >
                      {decoy.presets.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.title}
                        </option>
                      ))}
                    </select>
                    <Button
                      variant="secondary"
                      size="md"
                      disabled={
                        actionBusy !== null ||
                        (decoyTemplate === "custom" && !customDecoyHtml.trim())
                      }
                      title="Записать заглушку и перезагрузить nginx"
                      onClick={() => void handleApplyDecoy()}
                    >
                      {actionBusy === "decoy:apply" ? "Применяю..." : "Применить заглушку"}
                    </Button>
                  </div>
                </div>

                {showCustomDecoy && (
                  <div className="mt-3 space-y-2 border-t border-[var(--border)] pt-3">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                      <span>Вставьте HTML-код главной страницы или загрузите файл .html:</span>
                      <label className="cursor-pointer rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--surface-elevated)] px-2.5 py-1 text-xs font-medium text-[var(--text)] transition-colors hover:bg-[var(--surface-hover)]">
                        Загрузить .html
                        <input
                          type="file"
                          accept=".html,.htm,text/html"
                          className="hidden"
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (!file) return;
                            const reader = new FileReader();
                            reader.onload = () => {
                              setCustomDecoyHtml(String(reader.result ?? ""));
                            };
                            reader.readAsText(file);
                          }}
                        />
                      </label>
                    </div>
                    <textarea
                      rows={5}
                      value={customDecoyHtml}
                      onChange={(e) => setCustomDecoyHtml(e.target.value)}
                      placeholder="<!doctype html><html><head><title>My Site</title></head><body><h1>Hello</h1></body></html>"
                      className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] p-3 font-mono text-xs text-[var(--text)]"
                    />
                  </div>
                )}
              </Card>
            )}
          </section>

          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
                Сервисы стека
              </h2>
              <div className="flex items-center gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={actionBusy !== null}
                  onClick={() => void handleSyncClients()}
                >
                  <Users className="h-3.5 w-3.5" />
                  {actionBusy === "stack:sync" ? "Синк..." : "Синк клиентов"}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={actionBusy !== null}
                  onClick={() =>
                    setConfirmAction({
                      title: `Развернуть VPN-стек на ${server.name}?`,
                      description:
                        "Все контейнеры стека будут пересобраны и перезапущены. Активные клиентские соединения кратковременно прервутся.",
                      confirmLabel: "Развернуть стек",
                      run: handleDeployStack,
                    })
                  }
                >
                  <Rocket className="h-3.5 w-3.5 text-[var(--accent)]" />
                  {actionBusy === "stack:deploy" ? "Разворачиваю..." : "Развернуть стек"}
                </Button>
              </div>
            </div>

            {initialLoading && services.length === 0 ? (
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
                {[0, 1, 2].map((i) => (
                  <Card key={i} padding="md" className="space-y-3">
                    <div className="flex items-center justify-between">
                      <Skeleton className="h-5 w-36" />
                      <Skeleton className="h-5 w-16 rounded-full" />
                    </div>
                    <Skeleton className="h-4 w-full" />
                    <Skeleton className="h-4 w-4/5" />
                    <div className="flex gap-2 pt-2">
                      <Skeleton className="h-8 flex-1" />
                      <Skeleton className="h-8 w-20" />
                    </div>
                  </Card>
                ))}
              </div>
            ) : error && services.length === 0 ? (
              <Card padding="md" className="flex flex-wrap items-center justify-between gap-3 border-[var(--err-border)] bg-[var(--err-soft)]/50">
                <div className="text-sm text-[var(--err)]">
                  Не удалось получить список сервисов с vps-agent: {error}
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={refreshing}
                  onClick={() => void loadAgentData()}
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
                  Повторить
                </Button>
              </Card>
            ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              {services.map((svc) => {
                const isOptional = ["amneziawg", "warp", "adguard"].includes(svc.name);
                const statusBarClass = svc.running
                  ? "bg-[var(--accent)]"
                  : !svc.enabled
                    ? "bg-[var(--border-strong)]"
                    : "bg-[var(--warn)]";
                const statusTone = svc.running
                  ? "ok"
                  : !svc.enabled
                    ? "neutral"
                    : "warn";
                const hasTuning =
                  svc.name === "xray" ||
                  svc.name === "amneziawg" ||
                  svc.name === "hysteria2";

                const tuningSummary =
                  svc.name === "xray"
                    ? `uTLS: ${String(svc.details?.utls_fingerprint ?? "firefox")}${
                        svc.details?.block_ru_traffic ? " · block RU" : ""
                      }${svc.details?.enable_https_proxy ? " · HTTPS proxy" : ""}`
                    : svc.name === "amneziawg"
                      ? `AWG v${String(svc.details?.protocol_version ?? "3.1")}`
                      : svc.name === "hysteria2"
                        ? svc.details?.port_hopping
                          ? `Hopping: ${String(svc.details.port_hopping)}`
                          : "Hopping: выкл"
                        : "";

                return (
                  <Card
                    key={svc.name}
                    padding="none"
                    className="flex flex-col justify-between overflow-hidden"
                  >
                    <div className={`h-0.5 w-full ${statusBarClass}`} />
                    <div className="flex flex-1 flex-col justify-between p-5">
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <h3 className="text-base font-semibold text-[var(--text)]">
                            {svc.title}
                          </h3>
                          <Badge tone={statusTone} dot>
                            {svc.running ? "running" : !svc.enabled ? "disabled" : svc.state}
                          </Badge>
                        </div>

                        <p className="mt-2 text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
                          {svc.description}
                        </p>

                        {hasTuning && (
                          <details
                            open={advancedMode}
                            className="group mt-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)]/60"
                          >
                            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2 text-xs text-[var(--text-secondary)] select-none hover:text-[var(--text)]">
                              <span className="inline-flex min-w-0 items-center gap-1.5">
                                <SlidersHorizontal className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                                <span className="font-mono-tabular truncate">
                                  {tuningSummary}
                                </span>
                              </span>
                              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform group-open:rotate-180" />
                            </summary>

                            <div className="space-y-2 border-t border-[var(--border)] px-3 py-2.5 text-xs">
                              {svc.name === "xray" && (
                                <>
                                  <div className="flex items-center justify-between gap-2">
                                    <span className="text-[var(--text-secondary)]">
                                      {svc.details?.self_steal_active ? "Self-Steal · " : ""}
                                      uTLS отпечаток
                                    </span>
                                    <select
                                      disabled={actionBusy !== null}
                                      value={String(svc.details?.utls_fingerprint ?? "firefox")}
                                      onChange={(e) => void handleChangeUtls(e.target.value)}
                                      className={COMPACT_SELECT_CLASS}
                                    >
                                      <option value="firefox">firefox</option>
                                      <option value="chrome">chrome</option>
                                      <option value="safari">safari</option>
                                    </select>
                                  </div>

                                  <div className="flex items-center justify-between gap-2">
                                    <span className="text-[var(--text-secondary)]">
                                      Блок РФ (geoip:ru)
                                    </span>
                                    <button
                                      type="button"
                                      disabled={actionBusy !== null}
                                      onClick={() =>
                                        void handleToggleBlockRu(
                                          Boolean(svc.details?.block_ru_traffic)
                                        )
                                      }
                                      className={`rounded-[var(--radius-sm)] border px-2 py-0.5 text-xs font-medium transition-colors disabled:opacity-45 ${
                                        svc.details?.block_ru_traffic
                                          ? "border-[var(--ok-border)] bg-[var(--ok-soft)] text-[var(--ok)]"
                                          : "border-[var(--border-strong)] bg-[var(--surface-elevated)] text-[var(--text-secondary)] hover:text-[var(--text)]"
                                      }`}
                                    >
                                      {svc.details?.block_ru_traffic ? "Вкл" : "Выкл"}
                                    </button>
                                  </div>

                                  <div className="flex items-center justify-between gap-2">
                                    <span className="text-[var(--text-secondary)]">
                                      HTTPS-прокси (:
                                      {String(svc.details?.https_proxy_port ?? 18443)})
                                    </span>
                                    <button
                                      type="button"
                                      disabled={actionBusy !== null}
                                      onClick={() =>
                                        void handleToggleHttpsProxy(
                                          Boolean(svc.details?.enable_https_proxy)
                                        )
                                      }
                                      className={`rounded-[var(--radius-sm)] border px-2 py-0.5 text-xs font-medium transition-colors disabled:opacity-45 ${
                                        svc.details?.enable_https_proxy
                                          ? "border-[var(--ok-border)] bg-[var(--ok-soft)] text-[var(--ok)]"
                                          : "border-[var(--border-strong)] bg-[var(--surface-elevated)] text-[var(--text-secondary)] hover:text-[var(--text)]"
                                      }`}
                                    >
                                      {svc.details?.enable_https_proxy ? "Вкл" : "Выкл"}
                                    </button>
                                  </div>
                                </>
                              )}

                              {svc.name === "amneziawg" && (
                                <div className="flex items-center justify-between gap-2">
                                  <span className="text-[var(--text-secondary)]">
                                    Версия протокола
                                  </span>
                                  <select
                                    disabled={actionBusy !== null}
                                    value={String(svc.details?.protocol_version ?? "3.1")}
                                    onChange={(e) => {
                                      const nextVer = e.target.value;
                                      setConfirmAction({
                                        title: `Переключить AmneziaWG на версию ${nextVer}?`,
                                        description:
                                          "Контейнер AmneziaWG будет перезапущен, а существующие .conf / QR клиентов потребуют повторной выдачи.",
                                        confirmLabel: `Переключить на ${nextVer}`,
                                        danger: true,
                                        run: () => handleChangeAwgVersion(nextVer),
                                      });
                                    }}
                                    className={COMPACT_SELECT_CLASS}
                                  >
                                    <option value="3.1">3.1 (рекомендуется)</option>
                                    <option value="1.5">1.5 (Legacy / Keenetic)</option>
                                  </select>
                                </div>
                              )}

                              {svc.name === "hysteria2" && (
                                <form
                                  onSubmit={(e) => {
                                    e.preventDefault();
                                    const input = e.currentTarget.elements.namedItem(
                                      "portHopping"
                                    ) as HTMLInputElement | null;
                                    void handleApplyPortHopping(input?.value ?? "");
                                  }}
                                  className="flex items-center justify-between gap-2"
                                >
                                  <span className="shrink-0 text-[var(--text-secondary)]">
                                    Hopping
                                  </span>
                                  <div className="flex items-center gap-1.5">
                                    <input
                                      name="portHopping"
                                      type="text"
                                      defaultValue={String(svc.details?.port_hopping ?? "")}
                                      placeholder="20000-20999"
                                      disabled={actionBusy !== null}
                                      className="h-7 w-28 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg)] px-2 font-mono text-xs text-[var(--text)]"
                                    />
                                    <Button
                                      type="submit"
                                      variant="secondary"
                                      size="sm"
                                      disabled={actionBusy !== null}
                                      className="h-7 px-2"
                                    >
                                      ОК
                                    </Button>
                                  </div>
                                </form>
                              )}
                            </div>
                          </details>
                        )}

                        {advancedMode && (
                          <pre className="mt-3 overflow-x-auto rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg)] p-2.5 font-mono text-xs text-[var(--text-secondary)]">
                            {JSON.stringify(svc.details, null, 2)}
                          </pre>
                        )}
                      </div>

                      <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-3">
                        {isOptional && (
                          <Button
                            variant={svc.enabled ? "danger" : "primary"}
                            size="sm"
                            disabled={actionBusy !== null}
                            onClick={() => void handleToggleOptionalService(svc)}
                          >
                            {actionBusy === `${svc.name}:toggle`
                              ? "Применяю..."
                              : svc.enabled
                                ? "Отключить"
                                : "Включить"}
                          </Button>
                        )}
                        {svc.name === "amneziawg" ? (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={actionBusy !== null}
                            onClick={() => void handleOpenQuickConfig()}
                            className="flex-1"
                          >
                            <Download className="h-3.5 w-3.5 shrink-0" />
                            QR / .conf
                          </Button>
                        ) : (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={actionBusy !== null}
                            title="Записать конфигурацию на диск. Контейнер не перезапускается."
                            onClick={() => void handleServiceAction(svc.name, "apply")}
                            className="flex-1"
                          >
                            <Wrench className="h-3.5 w-3.5 shrink-0" />
                            Сохранить конфиг
                          </Button>
                        )}
                        {svc.enabled && svc.state === "missing" ? (
                          <Button
                            variant="primary"
                            size="sm"
                            disabled={actionBusy !== null}
                            onClick={() =>
                    setConfirmAction({
                      title: `Развернуть VPN-стек на ${server.name}?`,
                      description:
                        "Все контейнеры стека будут пересобраны и перезапущены. Активные клиентские соединения кратковременно прервутся.",
                      confirmLabel: "Развернуть стек",
                      run: handleDeployStack,
                    })
                  }
                          >
                            <Rocket className="h-3.5 w-3.5 shrink-0" />
                            Запустить
                          </Button>
                        ) : (
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={actionBusy !== null || !svc.enabled}
                            onClick={() =>
                              setConfirmAction({
                                title: `Перезапустить ${svc.title} на ${server.name}?`,
                                description: `Будет перезапущен только контейнер «${svc.title}». Активные соединения этого сервиса прервутся.`,
                                confirmLabel: "Перезапустить",
                                danger: true,
                                run: () => handleServiceAction(svc.name, "restart"),
                              })
                            }
                            title="Перезапустить сервис"
                          >
                            <RotateCw className="h-3.5 w-3.5 shrink-0" />
                            Перезапустить
                          </Button>
                        )}
                      </div>
                    </div>
                  </Card>
                );
              })}
            </div>
            )}
          </section>
        </>
      )}

      {quickModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
          <Card
            elevated
            padding="lg"
            className="w-full max-w-xl shadow-[var(--shadow-popover)]"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-[var(--text)]">
                  {quickModal.title}
                </h3>
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                  {quickModal.subtitle}
                </p>
              </div>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setQuickModal(null)}
                aria-label="Закрыть окно"
                className="h-8 w-8"
              >
                <X className="h-4 w-4" />
              </Button>
            </div>

            {quickModal.qrDataUrl && (
              <div className="mt-4 flex justify-center">
                <div className="rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-white p-3">
                  <img
                    src={quickModal.qrDataUrl}
                    alt="QR-код AmneziaWG"
                    className="h-56 w-56 object-contain"
                    style={{ imageRendering: "pixelated" }}
                  />
                </div>
              </div>
            )}

            <pre className="mt-4 max-h-52 overflow-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] p-3 font-mono text-xs whitespace-pre-wrap break-all text-[var(--text-secondary)]">
              {quickModal.content}
            </pre>

            <div className="mt-4 flex justify-end gap-2">
              {quickModal.filename && (
                <Button
                  variant="secondary"
                  size="md"
                  onClick={() => {
                    const blob = new Blob([quickModal.content], {
                      type: "text/plain;charset=utf-8",
                    });
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = quickModal.filename!;
                    a.click();
                    URL.revokeObjectURL(url);
                  }}
                >
                  <Download className="h-4 w-4" />
                  Скачать {quickModal.filename}
                </Button>
              )}
              <Button
                variant="primary"
                size="md"
                onClick={async () => {
                  await navigator.clipboard.writeText(quickModal.content);
                  setQuickCopied(true);
                  toast.ok("Конфиг скопирован в буфер обмена.");
                  setTimeout(() => setQuickCopied(false), 1800);
                }}
              >
                {quickCopied ? (
                  <Check className="h-4 w-4" />
                ) : (
                  <Copy className="h-4 w-4" />
                )}
                {quickCopied ? "Скопировано" : "Копировать"}
              </Button>
            </div>
          </Card>
        </div>
      )}
      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={confirmAction?.title ?? ""}
        description={confirmAction?.description ?? ""}
        confirmLabel={confirmAction?.confirmLabel ?? "Подтвердить"}
        danger={confirmAction?.danger}
        busy={actionBusy !== null}
        onConfirm={() => {
          const act = confirmAction;
          setConfirmAction(null);
          if (act) void act.run();
        }}
        onCancel={() => setConfirmAction(null)}
      />
    </div>
  );
}
