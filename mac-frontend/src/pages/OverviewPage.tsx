import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  GitBranch,
  Globe,
  Laptop,
  PlugZap,
  Plus,
  RefreshCw,
  Server,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Users,
  Wifi,
  WifiOff,
} from "lucide-react";
import { motion } from "motion/react";
import { api, formatBytes } from "../api/client";
import { NodeInspectorDrawer } from "../components/NodeInspectorDrawer";
import type { PageTab } from "../components/Sidebar";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  PageHeader,
  Skeleton,
  Sparkline,
  useToast,
  type BadgeTone,
} from "../components/ui";
import type {
  CascadeItem,
  ClientRecord,
  FleetHealthReport,
  FleetServerHealth,
  ServerItem,
  SubscriptionSettings,
  WatchdogStatus,
} from "../types";

interface OverviewPageProps {
  servers: ServerItem[];
  onSelectServer: (id: string) => void;
  onSelectTab: (tab: PageTab) => void;
  onRefreshServers: () => Promise<void>;
  onOpenAddServer: () => void;
}

const SERVICE_SHORT_LABELS: Record<string, string> = {
  xray: "Xray",
  hysteria2: "Hysteria2",
  amneziawg: "AWG",
  gateway: "Gateway",
  adguard: "AdGuard",
  warp: "WARP",
};

type FleetFilter = "all" | "ok" | "issues";

function overallMeta(overall: FleetServerHealth["overall"]): {
  label: string;
  tone: BadgeTone;
} {
  switch (overall) {
    case "ok":
      return { label: "Работает", tone: "ok" };
    case "warn":
      return { label: "Внимание", tone: "warn" };
    case "fail":
      return { label: "Сбой", tone: "err" };
    default:
      return { label: "Офлайн", tone: "neutral" };
  }
}

function eventTone(level: string): BadgeTone {
  switch (level) {
    case "fail":
      return "err";
    case "warn":
      return "warn";
    case "recovered":
      return "ok";
    default:
      return "accent";
  }
}

function formatShortTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatEventTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

interface OverviewCacheSnapshot {
  fleet: FleetHealthReport | null;
  clients: ClientRecord[];
  cascades: CascadeItem[];
  watchdog: WatchdogStatus | null;
  subSettings: SubscriptionSettings | null;
  lastUpdatedAt: string | null;
}

interface NodeHistorySeries {
  cpu: number[];
  ram: number[];
  rtt: number[];
}

interface FleetHistoryStore {
  avgRtt: number[];
  onlineClients: number[];
  healthyRatio: number[];
  totalTrafficGb: number[];
  byServer: Record<string, NodeHistorySeries>;
}

const MAX_HISTORY_POINTS = 24;

// Module-level SWR cache + real-time SSE telemetry history ring buffer.
let overviewCache: OverviewCacheSnapshot | null = null;
const telemetryHistory: FleetHistoryStore = {
  avgRtt: [],
  onlineClients: [],
  healthyRatio: [],
  totalTrafficGb: [],
  byServer: {},
};

function pushPoint(arr: number[], val: number): void {
  if (!Number.isFinite(val)) return;
  arr.push(val);
  if (arr.length > MAX_HISTORY_POINTS) {
    arr.splice(0, arr.length - MAX_HISTORY_POINTS);
  }
}

function recordFleetSample(report: FleetHealthReport): void {
  const rtts = report.servers
    .map((s) => s.from_mac?.tcp_443_rtt_ms)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (rtts.length > 0) {
    const avg = rtts.reduce((a, b) => a + b, 0) / rtts.length;
    pushPoint(telemetryHistory.avgRtt, Math.round(avg * 10) / 10);
  }
  const total = Math.max(1, report.summary.total);
  pushPoint(telemetryHistory.healthyRatio, Math.round((report.summary.ok / total) * 100));

  for (const s of report.servers) {
    if (!telemetryHistory.byServer[s.server_id]) {
      telemetryHistory.byServer[s.server_id] = { cpu: [], ram: [], rtt: [] };
    }
    const bucket = telemetryHistory.byServer[s.server_id];
    if (s.cpu_percent !== null) pushPoint(bucket.cpu, s.cpu_percent);
    if (s.ram_percent !== null) pushPoint(bucket.ram, s.ram_percent);
    if (s.from_mac?.tcp_443_rtt_ms != null) {
      pushPoint(bucket.rtt, s.from_mac.tcp_443_rtt_ms);
    }
  }
}

function recordClientsSample(clients: ClientRecord[]): void {
  const onlineCount = clients.filter((c) => c.online).length;
  pushPoint(telemetryHistory.onlineClients, onlineCount);
  const totalBytes = clients.reduce(
    (sum, c) => sum + (c.traffic_total_bytes || 0),
    0
  );
  pushPoint(telemetryHistory.totalTrafficGb, Number((totalBytes / 1024 ** 3).toFixed(2)));
}

/**
 * Ensures sparklines render a clean baseline line even on the very first SSE tick,
 * then evolve organically with every live update.
 */
function safeSeries(arr: number[], current: number | null): number[] {
  if (arr.length >= 2) return arr;
  const v = current ?? arr[0] ?? 0;
  return [v, v];
}

function metricValueClass(pct: number | null): string {
  if (pct === null) return "text-[var(--text-muted)]";
  if (pct >= 85) return "text-[var(--err)] font-semibold";
  if (pct >= 65) return "text-[var(--warn)] font-semibold";
  return "text-[var(--text)]";
}

function FlowConnector({ failover }: { failover: boolean }) {
  const color = failover ? "var(--warn)" : "var(--accent)";
  return (
    <div className="relative flex min-w-[36px] flex-1 items-center justify-center px-1">
      <svg
        viewBox="0 0 80 18"
        className="h-4 w-full max-w-[96px] overflow-visible"
        aria-hidden="true"
      >
        <line
          x1="2"
          y1="9"
          x2="72"
          y2="9"
          stroke={color}
          strokeOpacity="0.24"
          strokeWidth="1.5"
        />
        <line
          x1="2"
          y1="9"
          x2="72"
          y2="9"
          stroke={color}
          strokeWidth="1.8"
          strokeLinecap="round"
          className="gut-flow-line"
        />
        <polyline
          points="67,5 73,9 67,13"
          fill="none"
          stroke={color}
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </div>
  );
}

export function OverviewPage({
  servers,
  onSelectServer,
  onSelectTab,
  onRefreshServers,
  onOpenAddServer,
}: OverviewPageProps) {
  const toast = useToast();
  const [fleet, setFleet] = useState<FleetHealthReport | null>(
    () => overviewCache?.fleet ?? null
  );
  const [clients, setClients] = useState<ClientRecord[]>(
    () => overviewCache?.clients ?? []
  );
  const [cascades, setCascades] = useState<CascadeItem[]>(
    () => overviewCache?.cascades ?? []
  );
  const [watchdog, setWatchdog] = useState<WatchdogStatus | null>(
    () => overviewCache?.watchdog ?? null
  );
  const [subSettings, setSubSettings] = useState<SubscriptionSettings | null>(
    () => overviewCache?.subSettings ?? null
  );
  const [loading, setLoading] = useState(() => overviewCache === null);
  const [refreshing, setRefreshing] = useState(false);
  const [bgRefreshing, setBgRefreshing] = useState(false);
  const [sseConnected, setSseConnected] = useState(false);
  const [connectingAll, setConnectingAll] = useState(false);
  const [busyCascadeId, setBusyCascadeId] = useState<string | null>(null);
  const [confirmFailoverCascade, setConfirmFailoverCascade] =
    useState<CascadeItem | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string | null>(
    () => overviewCache?.lastUpdatedAt ?? null
  );
  const [fleetFilter, setFleetFilter] = useState<FleetFilter>("all");
  const [inspectedServerId, setInspectedServerId] = useState<string | null>(null);
  const [, setHistoryTick] = useState(0);

  const inFlightRef = useRef(false);
  const lastFetchMsRef = useRef(0);
  const fastRetryCountRef = useRef(0);
  const retryTimerRef = useRef<number | null>(null);
  const hasFleetRef = useRef(
    overviewCache?.fleet !== null && overviewCache?.fleet !== undefined
  );

  const syncCache = useCallback((patch: Partial<OverviewCacheSnapshot>) => {
    overviewCache = {
      fleet: overviewCache?.fleet ?? null,
      clients: overviewCache?.clients ?? [],
      cascades: overviewCache?.cascades ?? [],
      watchdog: overviewCache?.watchdog ?? null,
      subSettings: overviewCache?.subSettings ?? null,
      lastUpdatedAt: overviewCache?.lastUpdatedAt ?? null,
      ...patch,
    };
  }, []);

  const loadAll = useCallback(
    async (isManual = false, includeFleet = true) => {
      if (inFlightRef.current && !isManual) return;
      inFlightRef.current = true;
      if (isManual) {
        fastRetryCountRef.current = 0;
        setRefreshing(true);
      } else {
        setBgRefreshing(true);
      }
      try {
        const [fleetRes, clientsRes, cascadesRes, wdRes, subRes] =
          await Promise.allSettled([
            includeFleet
              ? api.getFleetHealth(false, isManual)
              : Promise.resolve(null),
            api.listClients(),
            api.listCascades(),
            api.getWatchdogStatus(),
            api.getSubscriptionSettings(false),
          ]);
        let needsFastRetry = false;
        const patch: Partial<OverviewCacheSnapshot> = {};
        if (fleetRes.status === "fulfilled" && fleetRes.value !== null) {
          setFleet(fleetRes.value);
          hasFleetRef.current = true;
          patch.fleet = fleetRes.value;
          recordFleetSample(fleetRes.value);
          needsFastRetry = fleetRes.value.servers.some(
            (s) =>
              s.overall === "offline" ||
              s.issues.some((i) => i.id === "agent_diagnostics_incomplete")
          );
        }
        if (clientsRes.status === "fulfilled") {
          setClients(clientsRes.value);
          patch.clients = clientsRes.value;
          recordClientsSample(clientsRes.value);
        }
        if (cascadesRes.status === "fulfilled") {
          setCascades(cascadesRes.value);
          patch.cascades = cascadesRes.value;
        }
        if (wdRes.status === "fulfilled") {
          setWatchdog(wdRes.value);
          patch.watchdog = wdRes.value;
        }
        if (subRes.status === "fulfilled") {
          setSubSettings(subRes.value);
          patch.subSettings = subRes.value;
        }
        const nowIso = new Date().toISOString();
        lastFetchMsRef.current = Date.now();
        setLastUpdatedAt(nowIso);
        patch.lastUpdatedAt = nowIso;
        syncCache(patch);
        setHistoryTick((t) => t + 1);

        if (retryTimerRef.current !== null) {
          window.clearTimeout(retryTimerRef.current);
          retryTimerRef.current = null;
        }
        if (needsFastRetry && fastRetryCountRef.current < 2) {
          fastRetryCountRef.current += 1;
          retryTimerRef.current = window.setTimeout(() => {
            retryTimerRef.current = null;
            void loadAll(false, true);
          }, 4000);
        } else if (!needsFastRetry) {
          fastRetryCountRef.current = 0;
        }
      } finally {
        inFlightRef.current = false;
        setLoading(false);
        setRefreshing(false);
        setBgRefreshing(false);
      }
    },
    [syncCache]
  );

  // Live SSE push from mac-backend FleetHealthCache
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const es = new EventSource(api.getFleetStreamUrl());
    es.onopen = () => {
      setSseConnected(true);
      if (!hasFleetRef.current) {
        void loadAll(false, true);
      }
    };
    es.onerror = () => setSseConnected(false);
    es.addEventListener("fleet", (ev) => {
      try {
        const report = JSON.parse((ev as MessageEvent).data) as FleetHealthReport;
        const nowIso = new Date().toISOString();
        setFleet(report);
        hasFleetRef.current = true;
        recordFleetSample(report);
        setLastUpdatedAt(nowIso);
        setLoading(false);
        setSseConnected(true);
        syncCache({ fleet: report, lastUpdatedAt: nowIso });
        setHistoryTick((t) => t + 1);
      } catch {
        // ignore malformed chunk
      }
    });
    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [loadAll, syncCache]);

  useEffect(() => {
    void loadAll(false, true);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      void loadAll(false, !sseConnected || !hasFleetRef.current);
    }, 15000);

    const handleVisible = () => {
      if (document.visibilityState === "hidden") return;
      if (Date.now() - lastFetchMsRef.current >= 5000 || !hasFleetRef.current) {
        void loadAll(false, !sseConnected || !hasFleetRef.current);
      }
    };
    document.addEventListener("visibilitychange", handleVisible);
    window.addEventListener("focus", handleVisible);

    return () => {
      window.clearInterval(timer);
      if (retryTimerRef.current !== null) {
        window.clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      document.removeEventListener("visibilitychange", handleVisible);
      window.removeEventListener("focus", handleVisible);
    };
  }, [loadAll, sseConnected]);

  const handleConnectAll = async () => {
    setConnectingAll(true);
    try {
      await api.connectAllServers();
      await onRefreshServers();
      await loadAll(true, true);
      toast.ok("Туннели к серверам обновлены.");
    } catch (err) {
      toast.err(
        err instanceof Error ? err.message : "Не удалось подключить серверы"
      );
    } finally {
      setConnectingAll(false);
    }
  };

  const executeToggleFailover = async () => {
    const c = confirmFailoverCascade;
    if (!c) return;
    setBusyCascadeId(c.id);
    try {
      const res = await api.toggleCascadeFailover(c.id, !c.entry_failover_active);
      toast.ok(res.message);
      setConfirmFailoverCascade(null);
      await loadAll(false, true);
    } catch (err) {
      toast.err(
        err instanceof Error ? err.message : "Не удалось переключить резерв"
      );
    } finally {
      setBusyCascadeId(null);
    }
  };

  const clientStats = useMemo(() => {
    const active = clients.filter((c) => c.status === "active");
    const online = clients.filter((c) => c.online);
    const expiringSoon = active
      .filter((c) => c.days_left !== null && c.days_left <= 7)
      .sort((a, b) => (a.days_left ?? 999) - (b.days_left ?? 999));
    const expired = clients.filter((c) => c.status === "expired");
    const totalUp = clients.reduce((sum, c) => sum + (c.traffic_up_bytes || 0), 0);
    const totalDown = clients.reduce((sum, c) => sum + (c.traffic_down_bytes || 0), 0);
    const topTraffic = [...clients]
      .sort((a, b) => (b.traffic_total_bytes || 0) - (a.traffic_total_bytes || 0))
      .slice(0, 5);
    return {
      total: clients.length,
      active: active.length,
      online,
      expiringSoon,
      expired: expired.length,
      totalUp,
      totalDown,
      totalTraffic: totalUp + totalDown,
      topTraffic,
    };
  }, [clients]);

  const fleetSummary = fleet?.summary ?? {
    total: servers.length,
    ok: servers.filter((s) => s.tunnel?.state === "connected").length,
    warn: 0,
    fail: 0,
    offline: servers.filter((s) => s.tunnel?.state !== "connected").length,
  };

  const serverHealthById = useMemo(() => {
    const map = new Map<string, FleetServerHealth>();
    for (const s of fleet?.servers ?? []) {
      map.set(s.server_id, s);
    }
    return map;
  }, [fleet]);

  const avgRttMs = useMemo(() => {
    const rtts = (fleet?.servers ?? [])
      .map((s) => s.from_mac?.tcp_443_rtt_ms)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    if (rtts.length === 0) return null;
    return Math.round(rtts.reduce((a, b) => a + b, 0) / rtts.length);
  }, [fleet]);

  const totalIssues = useMemo(
    () =>
      (fleet?.servers ?? []).reduce(
        (acc, s) => acc + (s.issues?.length ?? 0),
        0
      ),
    [fleet]
  );

  const filteredServers = useMemo(() => {
    const list = fleet?.servers ?? [];
    if (fleetFilter === "ok") return list.filter((s) => s.overall === "ok");
    if (fleetFilter === "issues") return list.filter((s) => s.overall !== "ok");
    return list;
  }, [fleet, fleetFilter]);

  const activeCascades = useMemo(
    () => cascades.filter((c) => c.enabled && c.status === "active"),
    [cascades]
  );

  const inspectedServer = inspectedServerId
    ? serverHealthById.get(inspectedServerId) ?? null
    : null;

  const openServerDashboard = (serverId: string) => {
    onSelectServer(serverId);
    onSelectTab("dashboard");
  };

  const hasOffline = fleetSummary.offline > 0;
  const issueNodesCount = (fleet?.servers ?? []).filter(
    (s) => s.overall !== "ok"
  ).length;

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <PageHeader
        title="Сводка"
        meta="Живая телеметрия флота VPS, каскадных маршрутов и клиентов"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {lastUpdatedAt && (
              <span
                className="hidden items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1 font-mono-tabular text-[11.5px] text-[var(--text-secondary)] sm:inline-flex"
                title={
                  sseConnected
                    ? "Живой поток (SSE): обновления от серверов приходят автоматически"
                    : "Автообновление каждые 15 секунд и при возврате на вкладку"
                }
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    bgRefreshing || refreshing
                      ? "animate-ping bg-[var(--warn)]"
                      : sseConnected
                        ? "bg-[var(--ok)] shadow-[0_0_8px_var(--ok)]"
                        : "bg-[var(--accent)]"
                  }`}
                />
                <Clock className="h-3 w-3 text-[var(--text-muted)]" />
                {sseConnected ? "Live" : "Авто 15с"} · {formatShortTime(lastUpdatedAt)}
              </span>
            )}
            {hasOffline && (
              <Button
                variant="secondary"
                size="md"
                disabled={connectingAll}
                onClick={() => void handleConnectAll()}
              >
                <PlugZap
                  className={`h-4 w-4 ${connectingAll ? "animate-pulse" : ""}`}
                />
                {connectingAll ? "Подключаю..." : "Подключить все"}
              </Button>
            )}
            <Button
              variant="secondary"
              size="md"
              disabled={refreshing}
              onClick={() => {
                void onRefreshServers();
                void loadAll(true, true);
              }}
            >
              <RefreshCw
                className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`}
              />
              Обновить
            </Button>
            <Button variant="primary" size="md" onClick={onOpenAddServer}>
              <Plus className="h-4 w-4" />
              VPS
            </Button>
          </div>
        }
      />

      {/* Row 1: 4 Translucent Glass KPI Cards with Live SVG Sparklines (Variant B) */}
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        <Card padding="sm" className="flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span className="flex items-center gap-1.5 font-medium">
              <Server className="h-3.5 w-3.5 text-[var(--accent)]" />
              Серверы
            </span>
            <Badge
              tone={
                fleetSummary.fail > 0
                  ? "err"
                  : fleetSummary.warn > 0 || fleetSummary.offline > 0
                    ? "warn"
                    : "ok"
              }
              dot
            >
              {fleetSummary.fail > 0
                ? `${fleetSummary.fail} сбой`
                : fleetSummary.offline > 0
                  ? `${fleetSummary.offline} офлайн`
                  : fleetSummary.warn > 0
                    ? `${fleetSummary.warn} вним.`
                    : "Все в норме"}
            </Badge>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <div className="font-mono-tabular text-2xl font-semibold tracking-tight text-[var(--text)]">
                {fleetSummary.total - fleetSummary.offline}
                <span className="text-base font-normal text-[var(--text-muted)]">
                  {" "}
                  / {fleetSummary.total}
                </span>
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                {totalIssues === 0
                  ? "Без замечаний"
                  : `Замечаний: ${totalIssues}`}
              </div>
            </div>
            <Sparkline
              values={safeSeries(
                telemetryHistory.healthyRatio,
                fleetSummary.total > 0
                  ? Math.round((fleetSummary.ok / fleetSummary.total) * 100)
                  : 0
              )}
              width={92}
              height={30}
              min={0}
              max={100}
              stroke="var(--ok)"
              fill="var(--ok)"
            />
          </div>
        </Card>

        <Card padding="sm" className="flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span className="flex items-center gap-1.5 font-medium">
              <Users className="h-3.5 w-3.5 text-[var(--accent)]" />
              Клиенты
            </span>
            <Badge tone={clientStats.online.length > 0 ? "ok" : "neutral"} dot>
              {clientStats.online.length} онлайн
            </Badge>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <div className="font-mono-tabular text-2xl font-semibold tracking-tight text-[var(--text)]">
                {clientStats.active}
                <span className="text-base font-normal text-[var(--text-muted)]">
                  {" "}
                  / {clientStats.total}
                </span>
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                {clientStats.expiringSoon.length > 0
                  ? `Истекает ≤7д: ${clientStats.expiringSoon.length}`
                  : "Активных профилей"}
              </div>
            </div>
            <Sparkline
              values={safeSeries(
                telemetryHistory.onlineClients,
                clientStats.online.length
              )}
              width={92}
              height={30}
              min={0}
              stroke="var(--accent)"
              fill="var(--accent)"
            />
          </div>
        </Card>

        <Card padding="sm" className="flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span className="flex items-center gap-1.5 font-medium">
              <Activity className="h-3.5 w-3.5 text-[var(--accent)]" />
              Трафик флота
            </span>
            <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
              за всё время
            </span>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <div className="font-mono-tabular text-2xl font-semibold tracking-tight text-[var(--text)]">
                {formatBytes(clientStats.totalTraffic)}
              </div>
              <div className="font-mono-tabular mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                ↑ {formatBytes(clientStats.totalUp)} · ↓{" "}
                {formatBytes(clientStats.totalDown)}
              </div>
            </div>
            <Sparkline
              values={safeSeries(
                telemetryHistory.totalTrafficGb,
                Number((clientStats.totalTraffic / 1024 ** 3).toFixed(2))
              )}
              width={92}
              height={30}
              stroke="var(--accent)"
              fill="var(--accent)"
            />
          </div>
        </Card>

        <Card padding="sm" className="flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span className="flex items-center gap-1.5 font-medium">
              <Wifi className="h-3.5 w-3.5 text-[var(--accent)]" />
              Средний пинг 443
            </span>
            <Badge tone={watchdog?.running ? "ok" : "neutral"} dot>
              {watchdog?.running ? "Watchdog" : "WD выкл"}
            </Badge>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <div className="font-mono-tabular text-2xl font-semibold tracking-tight text-[var(--text)]">
                {avgRttMs !== null ? `${avgRttMs} мс` : "—"}
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                Каскадов: {activeCascades.length}/{cascades.length}
                {watchdog ? ` · реконнектов ${watchdog.reconnect_count}` : ""}
              </div>
            </div>
            <Sparkline
              values={safeSeries(telemetryHistory.avgRtt, avgRttMs)}
              width={92}
              height={30}
              min={0}
              stroke="var(--accent)"
              fill="var(--accent)"
            />
          </div>
        </Card>
      </div>

      {/* Row 2: Live Cascade Flow Signature Widget (Variant B) */}
      {(activeCascades.length > 0 || subSettings?.unified_domain) && (
        <Card padding="none">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-5 py-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-[var(--text)]">
                <GitBranch className="h-4 w-4 text-[var(--accent)]" />
                Живой поток каскадов
              </h2>
              {subSettings?.unified_domain && (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-0.5 font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                  <Globe className="h-3 w-3 text-[var(--accent)]" />
                  {subSettings.unified_domain}
                  {subSettings.multi_server_ids
                    ? ` · ${subSettings.multi_server_ids.length} VPS`
                    : ""}
                </span>
              )}
            </div>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onSelectTab("cascade")}
            >
              Настроить цепочки
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>

          {activeCascades.length === 0 ? (
            <div className="px-5 py-4 text-xs text-[var(--text-muted)]">
              Активных каскадных цепочек нет — трафик идёт напрямую через выбранные VPS.
            </div>
          ) : (
            <div className="divide-y divide-[var(--border)]">
              {activeCascades.map((c) => {
                const isFailover = c.entry_failover_active;
                const entryHealth = serverHealthById.get(c.entry_server_id);
                const exitHealth = serverHealthById.get(c.exit_server_id);
                const entryRtt = entryHealth?.from_mac?.tcp_443_rtt_ms;
                const exitRtt = exitHealth?.from_mac?.tcp_443_rtt_ms;
                const busy = busyCascadeId === c.id;

                return (
                  <div
                    key={c.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5"
                  >
                    {/* Animated visual route diagram */}
                    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 sm:flex-nowrap">
                      <span className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)]">
                        <Laptop className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                        Клиенты
                      </span>

                      <FlowConnector failover={isFailover} />

                      <button
                        type="button"
                        onClick={() => setInspectedServerId(c.entry_server_id)}
                        className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                          isFailover
                            ? "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)] line-through opacity-80"
                            : "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)] hover:brightness-110"
                        }`}
                        title="Открыть инспектор входного узла"
                      >
                        <span>{c.entry_server_name || "Мост"}</span>
                        {entryRtt != null && !isFailover && (
                          <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                            {Math.round(entryRtt)} мс
                          </span>
                        )}
                      </button>

                      <FlowConnector failover={isFailover} />

                      <button
                        type="button"
                        onClick={() => setInspectedServerId(c.exit_server_id)}
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs font-medium text-[var(--text)] transition-colors hover:border-[var(--accent-border)]"
                        title="Открыть инспектор выходного узла"
                      >
                        <span className="h-1.5 w-1.5 rounded-full bg-[var(--ok)]" />
                        <span>{c.exit_server_name || "Выход"}</span>
                        {exitRtt != null && (
                          <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                            {Math.round(exitRtt)} мс
                          </span>
                        )}
                      </button>

                      <FlowConnector failover={isFailover} />

                      <span className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs text-[var(--text-muted)]">
                        <Globe className="h-3.5 w-3.5" />
                        Интернет
                      </span>
                    </div>

                    {/* Status + Protected Failover Control */}
                    <div className="flex shrink-0 items-center gap-2">
                      <Badge tone={isFailover ? "warn" : "ok"} dot>
                        {isFailover ? "Резерв (прямой)" : "Каскад активен"}
                      </Badge>
                      <Button
                        variant={isFailover ? "primary" : "secondary"}
                        size="sm"
                        disabled={busy}
                        onClick={() => setConfirmFailoverCascade(c)}
                      >
                        {busy
                          ? "..."
                          : isFailover
                            ? "Вернуть каскад"
                            : "На резерв"}
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      )}

      {/* Row 3: Fleet & Live Telemetry Matrix (Dark Cockpit + Click to open Slide-Over Inspector) */}
      <Card padding="none">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-[var(--text)]">
              Флот и живая телеметрия
            </h2>
            <p className="mt-0.5 text-xs text-[var(--text-muted)]">
              Нажмите на любой сервер, чтобы открыть правый инспектор с перезапуском сервисов и метриками
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Segmented filter pills with layoutId */}
            <div className="inline-flex items-center rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-0.5">
              {(
                [
                  { id: "all", label: `Все (${(fleet?.servers ?? []).length})` },
                  { id: "ok", label: "В норме" },
                  {
                    id: "issues",
                    label:
                      issueNodesCount > 0
                        ? `Внимание (${issueNodesCount})`
                        : "Внимание",
                  },
                ] as { id: FleetFilter; label: string }[]
              ).map((tab) => {
                const active = fleetFilter === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setFleetFilter(tab.id)}
                    className={`relative rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                      active
                        ? "text-[var(--text)]"
                        : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                    }`}
                  >
                    {active && (
                      <motion.span
                        layoutId="gutpanel-fleet-filter-pill"
                        transition={{ type: "spring", stiffness: 460, damping: 36 }}
                        className="absolute inset-0 rounded-md border border-[var(--border-strong)] bg-[var(--surface-elevated)] shadow-xs"
                      />
                    )}
                    <span className="relative z-10">{tab.label}</span>
                  </button>
                );
              })}
            </div>

            <Button
              variant="ghost"
              size="sm"
              onClick={() => onSelectTab("diagnostics")}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              Диагностика
            </Button>
          </div>
        </div>

        {!fleet && (loading || servers.length > 0) ? (
          <div className="space-y-2.5 p-5">
            {[0, 1, 2, 3].map((idx) => (
              <Skeleton key={idx} className="gut-shimmer h-20 w-full rounded-xl" />
            ))}
          </div>
        ) : (fleet?.servers ?? []).length === 0 ? (
          <div className="p-8 text-center text-sm text-[var(--text-muted)]">
            Серверы пока не добавлены. Нажмите «+ VPS», чтобы подключить первый узел.
          </div>
        ) : filteredServers.length === 0 ? (
          <div className="p-6 text-center text-xs text-[var(--text-muted)]">
            Нет серверов в выбранном фильтре.
          </div>
        ) : (
          <div className="divide-y divide-[var(--border)]">
            {filteredServers.map((srv) => {
              const meta = overallMeta(srv.overall);
              const isOnline = srv.tunnel_state === "connected";
              const isInspected = inspectedServerId === srv.server_id;
              const nodeHistory = telemetryHistory.byServer[srv.server_id];

              return (
                <div
                  key={srv.server_id}
                  role="button"
                  tabIndex={0}
                  onClick={() => setInspectedServerId(srv.server_id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setInspectedServerId(srv.server_id);
                    }
                  }}
                  className={`group space-y-2.5 px-5 py-3.5 transition-colors duration-150 ${
                    isInspected
                      ? "bg-[var(--accent-soft)]/60"
                      : "hover:bg-[var(--surface-hover)]"
                  }`}
                >
                  {/* Top row: Server identity, clean status & ping, inspector trigger */}
                  <div className="flex flex-wrap items-center justify-between gap-2.5">
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          srv.overall === "ok"
                            ? "bg-[var(--ok)] shadow-[0_0_8px_var(--ok)]"
                            : srv.overall === "warn"
                              ? "bg-[var(--warn)]"
                              : srv.overall === "fail"
                                ? "bg-[var(--err)] shadow-[0_0_8px_var(--err)]"
                                : "bg-[var(--text-muted)]/50"
                        }`}
                      />
                      <span className="text-[14px] font-semibold text-[var(--text)]">
                        {srv.name}
                      </span>
                      {srv.overall !== "ok" && (
                        <Badge tone={meta.tone}>{meta.label}</Badge>
                      )}
                      <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
                        {srv.domain || srv.host || srv.ssh_alias}
                      </span>
                      {srv.from_mac?.tcp_443_ok ? (
                        <span className="font-mono-tabular inline-flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface-2)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]">
                          <Wifi className="h-3 w-3 text-[var(--ok)]" />
                          {srv.from_mac.tcp_443_rtt_ms !== null
                            ? `${Math.round(srv.from_mac.tcp_443_rtt_ms)} мс`
                            : "443 OK"}
                        </span>
                      ) : (
                        <span className="font-mono-tabular inline-flex items-center gap-1 rounded-md border border-[var(--err-border)] bg-[var(--err-soft)] px-2 py-0.5 text-[11px] text-[var(--err)]">
                          <WifiOff className="h-3 w-3" />
                          443 недоступен
                        </span>
                      )}
                      {srv.self_steal_active && (
                        <span className="hidden rounded border border-[var(--border)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)] sm:inline">
                          Self-Steal
                        </span>
                      )}
                      {srv.bbr_enabled && (
                        <span className="hidden rounded border border-[var(--border)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)] sm:inline">
                          BBR
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <Button
                        variant={isInspected ? "primary" : "ghost"}
                        size="sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          setInspectedServerId(srv.server_id);
                        }}
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5" />
                        Инспектор
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          openServerDashboard(srv.server_id);
                        }}
                        title="Открыть полную страницу сервера"
                      >
                        Узел
                        <ArrowRight className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>

                  {/* Bottom row: Dark-Cockpit neutral service chips + Inline CPU Sparkline + Labeled CPU/RAM/SSD */}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {srv.services.length > 0 ? (
                        srv.services.map((svc) => {
                          const label =
                            SERVICE_SHORT_LABELS[svc.name] || svc.title || svc.name;
                          const isBroken = svc.enabled && !svc.running;
                          const pillClass = !svc.enabled
                            ? "border-[var(--border)] bg-transparent text-[var(--text-muted)]"
                            : isBroken
                              ? "border-[var(--err-border)] bg-[var(--err-soft)] text-[var(--err)]"
                              : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-secondary)]";
                          const dotClass = !svc.enabled
                            ? "bg-[var(--text-muted)]/45"
                            : isBroken
                              ? "bg-[var(--err)]"
                              : "bg-[var(--ok)]";
                          return (
                            <span
                              key={svc.name}
                              title={`${svc.title}: ${svc.enabled ? (svc.running ? "работает" : "остановлен") : "отключён"}`}
                              className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-mono text-[11px] font-medium ${pillClass}`}
                            >
                              <span
                                className={`h-1.5 w-1.5 rounded-full ${dotClass}`}
                              />
                              {label}
                            </span>
                          );
                        })
                      ) : (
                        <span className="text-xs text-[var(--text-muted)]">
                          {isOnline
                            ? "Нет данных по сервисам"
                            : "SSH-туннель не подключён"}
                        </span>
                      )}
                    </div>

                    {isOnline && (
                      <div className="flex flex-wrap items-center gap-4 text-[11.5px]">
                        <div
                          className="hidden items-center sm:flex"
                          title="Живой график нагрузки CPU"
                        >
                          <Sparkline
                            values={safeSeries(
                              nodeHistory?.cpu ?? [],
                              srv.cpu_percent
                            )}
                            width={68}
                            height={20}
                            min={0}
                            max={100}
                            stroke="var(--accent)"
                            fill="var(--accent)"
                          />
                        </div>
                        <div className="font-mono-tabular flex items-center gap-3 text-[var(--text-muted)]">
                          <span title="Загрузка процессора (CPU)">
                            CPU{" "}
                            <span className={metricValueClass(srv.cpu_percent)}>
                              {srv.cpu_percent !== null
                                ? `${Math.round(srv.cpu_percent)}%`
                                : "—"}
                            </span>
                          </span>
                          <span title="Оперативная память (RAM)">
                            RAM{" "}
                            <span className={metricValueClass(srv.ram_percent)}>
                              {srv.ram_percent !== null
                                ? `${Math.round(srv.ram_percent)}%`
                                : "—"}
                            </span>
                          </span>
                          <span title="Занято на диске (SSD)">
                            SSD{" "}
                            <span className={metricValueClass(srv.disk_percent)}>
                              {srv.disk_percent !== null
                                ? `${Math.round(srv.disk_percent)}%`
                                : "—"}
                            </span>
                          </span>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Issues strip if any */}
                  {srv.issues && srv.issues.length > 0 && (
                    <div className="flex flex-wrap gap-2 pt-0.5">
                      {srv.issues.map((issue) => (
                        <div
                          key={issue.id}
                          title={issue.description || issue.title}
                          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs ${
                            issue.description ? "cursor-help" : ""
                          } ${
                            issue.severity === "fail"
                              ? "border-[var(--err-border)] bg-[var(--err-soft)] text-[var(--err)]"
                              : "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]"
                          }`}
                        >
                          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                          <span className="font-medium">{issue.title}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* Row 4: Clients Analytics + Watchdog Events */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card padding="none">
          <div className="flex items-center justify-between gap-2 border-b border-[var(--border)] px-5 py-3.5">
            <div>
              <h2 className="text-sm font-semibold text-[var(--text)]">
                Аналитика клиентов
              </h2>
              <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                Кто онлайн сейчас, истекающие подписки и топ трафика
              </p>
            </div>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onSelectTab("accesses")}
            >
              Все клиенты
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>

          <div className="space-y-4 p-5">
            {clientStats.online.length > 0 && (
              <div className="space-y-2">
                <div className="flex items-center justify-between text-xs font-medium text-[var(--text-secondary)]">
                  <span>Сейчас онлайн</span>
                  <span className="font-mono-tabular text-[var(--ok)]">
                    {clientStats.online.length}
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {clientStats.online.slice(0, 12).map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => onSelectTab("accesses")}
                      className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-0.5 text-xs font-medium text-[var(--text)] transition-colors hover:border-[var(--accent-border)]"
                    >
                      <span className="h-1.5 w-1.5 rounded-full bg-[var(--ok)]" />
                      {c.name}
                    </button>
                  ))}
                  {clientStats.online.length > 12 && (
                    <span className="rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-0.5 text-xs text-[var(--text-muted)]">
                      +{clientStats.online.length - 12}
                    </span>
                  )}
                </div>
              </div>
            )}

            {clientStats.expiringSoon.length > 0 && (
              <div className="space-y-2 rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] p-3">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--warn)]">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  Истекают в ближайшие 7 дней ({clientStats.expiringSoon.length})
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {clientStats.expiringSoon.slice(0, 8).map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => onSelectTab("accesses")}
                      className="inline-flex items-center gap-1 rounded-md border border-[var(--warn-border)] bg-[var(--bg)]/60 px-2 py-0.5 text-xs text-[var(--text)] transition-colors hover:brightness-110"
                    >
                      <span>{c.name}</span>
                      <span className="font-mono-tabular text-[11px] text-[var(--warn)]">
                        {c.days_left}д
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="space-y-2.5">
              <div className="text-xs font-medium text-[var(--text-secondary)]">
                Топ по трафику
              </div>
              {clientStats.topTraffic.length === 0 ? (
                <div className="text-xs text-[var(--text-muted)]">
                  Клиенты пока не добавлены.
                </div>
              ) : (
                <div className="space-y-2.5">
                  {clientStats.topTraffic.map((c) => {
                    const total = c.traffic_total_bytes || 0;
                    const maxTotal = Math.max(
                      1,
                      clientStats.topTraffic[0]?.traffic_total_bytes || 0
                    );
                    const pct = Math.min(100, Math.round((total / maxTotal) * 100));
                    return (
                      <div key={c.id} className="space-y-1">
                        <div className="flex items-center justify-between text-xs">
                          <span className="flex items-center gap-2 font-medium text-[var(--text)]">
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                c.online
                                  ? "bg-[var(--ok)]"
                                  : "bg-[var(--text-muted)]/45"
                              }`}
                            />
                            {c.name}
                          </span>
                          <span className="font-mono-tabular text-[var(--text-secondary)]">
                            {formatBytes(total)}
                          </span>
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-2)]">
                          <div
                            className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-300"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </Card>

        <Card padding="none">
          <div className="flex items-center justify-between gap-2 border-b border-[var(--border)] px-5 py-3.5">
            <div>
              <h2 className="text-sm font-semibold text-[var(--text)]">
                Последние события мониторинга
              </h2>
              <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                Авто-переподключения, failover и статус Watchdog
              </p>
            </div>
            {watchdog?.last_check_at && (
              <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
                Проверка: {formatShortTime(watchdog.last_check_at)}
              </span>
            )}
          </div>

          {!watchdog || watchdog.recent_events.length === 0 ? (
            <div className="flex items-center gap-2.5 p-6 text-sm text-[var(--text-muted)]">
              <CheckCircle2 className="h-4 w-4 text-[var(--ok)]" />
              Инцидентов не зафиксировано — все узлы работают стабильно.
            </div>
          ) : (
            <div className="divide-y divide-[var(--border)]">
              {watchdog.recent_events.slice(0, 7).map((ev, idx) => (
                <div
                  key={`${ev.timestamp}-${idx}`}
                  className="flex items-start justify-between gap-3 px-5 py-3 text-xs"
                >
                  <div className="flex min-w-0 items-start gap-2.5">
                    <Badge tone={eventTone(ev.level)} className="mt-0.5 shrink-0">
                      {ev.level}
                    </Badge>
                    <div className="min-w-0">
                      <div className="font-medium text-[var(--text)]">
                        {ev.server_name}
                      </div>
                      <div className="mt-0.5 text-[var(--text-secondary)]">
                        {ev.detail}
                      </div>
                    </div>
                  </div>
                  <span className="font-mono-tabular shrink-0 text-[11px] text-[var(--text-muted)]">
                    {formatEventTime(ev.timestamp)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      {/* Right Slide-Over Node Inspector Drawer (Variant C signature!) */}
      <NodeInspectorDrawer
        server={inspectedServer}
        cpuHistory={safeSeries(
          inspectedServer
            ? telemetryHistory.byServer[inspectedServer.server_id]?.cpu ?? []
            : [],
          inspectedServer?.cpu_percent ?? null
        )}
        ramHistory={safeSeries(
          inspectedServer
            ? telemetryHistory.byServer[inspectedServer.server_id]?.ram ?? []
            : [],
          inspectedServer?.ram_percent ?? null
        )}
        rttHistory={safeSeries(
          inspectedServer
            ? telemetryHistory.byServer[inspectedServer.server_id]?.rtt ?? []
            : [],
          inspectedServer?.from_mac?.tcp_443_rtt_ms ?? null
        )}
        onClose={() => setInspectedServerId(null)}
        onOpenFullDashboard={openServerDashboard}
        onRefreshFleet={async () => {
          await onRefreshServers();
          await loadAll(true, true);
        }}
      />

      {/* Confirm Guard for Live Cascade Failover (P0 Audit Fix) */}
      <ConfirmDialog
        open={confirmFailoverCascade !== null}
        title={
          confirmFailoverCascade?.entry_failover_active
            ? "Вернуть трафик на каскад?"
            : "Переключить каскад на прямой резерв?"
        }
        description={
          confirmFailoverCascade?.entry_failover_active
            ? `Цепочка «${confirmFailoverCascade.name}» снова пойдёт через входной мост ${confirmFailoverCascade.entry_server_name} → ${confirmFailoverCascade.exit_server_name}.`
            : `Трафик цепочки «${confirmFailoverCascade?.name ?? ""}» пойдёт напрямую в ${confirmFailoverCascade?.exit_server_name ?? "выходной сервер"} в обход входного моста ${confirmFailoverCascade?.entry_server_name ?? ""}.\n\nПодписки клиентов будут автоматически перепубликованы.`
        }
        confirmLabel={
          confirmFailoverCascade?.entry_failover_active
            ? "Вернуть каскад"
            : "Переключить на резерв"
        }
        danger={!confirmFailoverCascade?.entry_failover_active}
        busy={busyCascadeId !== null}
        onConfirm={() => void executeToggleFailover()}
        onCancel={() => setConfirmFailoverCascade(null)}
      />
    </div>
  );
}
