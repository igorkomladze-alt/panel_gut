import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  CalendarPlus,
  Check,
  Gauge,
  GitBranch,
  Globe,
  Infinity as InfinityIcon,
  Layers,
  MoreHorizontal,
  Power,
  QrCode,
  RefreshCw,
  Search,
  Shield,
  SlidersHorizontal,
  Smartphone,
  Trash2,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import { QrModal } from "../components/QrModal";
import { UnifiedDecoyFields } from "../components/UnifiedDecoyFields";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Drawer,
  EmptyState,
  MetricBar,
  PageHeader,
  Skeleton,
  useToast,
  type BadgeTone,
} from "../components/ui";
import type {
  CascadeItem,
  ClientProtocol,
  ClientRecord,
  ServerItem,
  SubscriptionBundle,
  UnifiedCertificateStatus,
  UnifiedDecoyMode,
  UnifiedDecoyPayload,
} from "../types";

// Same presets as the per-server decoy picker (used when no connected server can supply the list).
const FALLBACK_DECOY_PRESETS: Array<{ id: string; title: string }> = [
  { id: "random", title: "Случайный (автовыбор под домен)" },
  { id: "cloud-platform", title: "Облачная платформа / Аналитика" },
  { id: "design-studio", title: "Архитектурная и дизайн-студия" },
  { id: "logistics-hub", title: "Логистика и грузоперевозки" },
  { id: "dev-journal", title: "Инженерный блог / Документация" },
  { id: "status-page", title: "Страница статуса сервисов" },
  { id: "custom", title: "Свой HTML (загруженный вручную)" },
];

const PROTOCOL_OPTIONS: Array<{ id: ClientProtocol; label: string; short: string }> = [
  { id: "vless_xhttp", label: "VLESS XHTTP", short: "XHTTP" },
  { id: "vless_vision", label: "VLESS Vision", short: "Vision" },
  { id: "hysteria2", label: "Hysteria2", short: "HY2" },
  { id: "amneziawg", label: "AmneziaWG", short: "AWG" },
];

const DEFAULT_PROTOCOLS: ClientProtocol[] = [
  "vless_xhttp",
  "vless_vision",
  "hysteria2",
  "amneziawg",
];

const INPUT_CLASS =
  "h-10 w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] px-3 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] transition-colors focus:border-[var(--accent)]";

function certificateLine(item: UnifiedCertificateStatus): string {
  if (item.state === "issued") {
    const left = typeof item.expires_in_days === "number" ? `, ещё ${item.expires_in_days} дн.` : "";
    return `${item.server_name}: сертификат выпущен${left}`;
  }
  if (item.state === "offline") return `${item.server_name}: узел не подключён`;
  if (item.state === "unknown") return `${item.server_name}: ${item.error || "статус неизвестен"}`;
  return `${item.server_name}: сертификат не выпущен`;
}

type StatusFilter = "all" | "active" | "expired" | "disabled";

function toggleProtocolInList(
  list: ClientProtocol[],
  proto: ClientProtocol
): ClientProtocol[] {
  return list.includes(proto) ? list.filter((p) => p !== proto) : [...list, proto];
}

function cascadeMatrixKey(cascadeId: string): string {
  return `cascade:${cascadeId}`;
}

function getClientCascadeProtocols(
  client: ClientRecord,
  cascadeId: string
): ClientProtocol[] {
  const key = cascadeMatrixKey(cascadeId);
  const srvMap = client.server_protocols ?? {};
  if (Object.prototype.hasOwnProperty.call(srvMap, key)) {
    return (srvMap[key] ?? []).filter(
      (p): p is ClientProtocol => p === "vless_xhttp" || p === "vless_vision"
    );
  }
  const globalSet = new Set(client.enabled_protocols ?? []);
  if (globalSet.has("vless_xhttp")) return ["vless_xhttp"];
  for (const plist of Object.values(srvMap)) {
    if ((plist ?? []).includes("vless_xhttp")) return ["vless_xhttp"];
  }
  return [];
}

function buildDefaultServerMatrix(
  servers: ServerItem[],
  baseProtocols: ClientProtocol[],
  cascadesList: CascadeItem[] = []
): Record<string, ClientProtocol[]> {
  const out: Record<string, ClientProtocol[]> = {};
  for (const srv of servers) {
    out[srv.id] = [...baseProtocols];
  }
  for (const c of cascadesList) {
    out[cascadeMatrixKey(c.id)] = baseProtocols.includes("vless_xhttp")
      ? ["vless_xhttp"]
      : [];
  }
  return out;
}

interface AccessesPageProps {
  server: ServerItem | null;
}

function clientStatusMeta(client: ClientRecord): { label: string; tone: BadgeTone } {
  switch (client.status) {
    case "active":
      return {
        label: client.online ? "Онлайн" : "Активен",
        tone: client.online ? "accent" : "ok",
      };
    case "expired":
      return { label: "Истёк срок", tone: "warn" };
    case "quota_exceeded":
      return { label: "Лимит трафика", tone: "err" };
    default:
      return { label: "Отключён", tone: "neutral" };
  }
}

export function AccessesPage({ server }: AccessesPageProps) {
  const toast = useToast();
  const [clients, setClients] = useState<ClientRecord[]>([]);
  const [allServers, setAllServers] = useState<ServerItem[]>([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [unlimitedTarget, setUnlimitedTarget] = useState<ClientRecord | null>(null);
  const [confirmSyncAll, setConfirmSyncAll] = useState(false);

  // Create drawer state
  const [createDrawerOpen, setCreateDrawerOpen] = useState(false);
  const [name, setName] = useState("");
  const [tgId, setTgId] = useState("");
  const [durationDays, setDurationDays] = useState("30");
  const [limitGb, setLimitGb] = useState("0");
  const [maxDevices, setMaxDevices] = useState("0");
  const [paymentNote, setPaymentNote] = useState("");
  const [createProtocols, setCreateProtocols] = useState<ClientProtocol[]>([
    ...DEFAULT_PROTOCOLS,
  ]);
  const [createMultiServer, setCreateMultiServer] = useState(true);
  const [createServerMatrix, setCreateServerMatrix] = useState<
    Record<string, ClientProtocol[]>
  >({});
  const [creating, setCreating] = useState(false);

  // Protocol editor drawer state
  const [editingProtoClient, setEditingProtoClient] = useState<ClientRecord | null>(null);
  const [editProtocols, setEditProtocols] = useState<ClientProtocol[]>([
    ...DEFAULT_PROTOCOLS,
  ]);
  const [editMultiServer, setEditMultiServer] = useState(true);
  const [editServerMatrix, setEditServerMatrix] = useState<
    Record<string, ClientProtocol[]>
  >({});
  const [savingProtos, setSavingProtos] = useState(false);

  // Unified subscription domain & multi-subscription servers / cascades
  const [unifiedSubDomain, setUnifiedSubDomain] = useState("");
  const [multiServerIds, setMultiServerIds] = useState<string[] | null>(null);
  const [cascades, setCascades] = useState<CascadeItem[]>([]);
  const [savingMultiSelection, setSavingMultiSelection] = useState(false);
  const [multiSelectionNotice, setMultiSelectionNotice] = useState<string | null>(null);
  const multiNoticeTimerRef = useRef<number | null>(null);
  const [bulkAccessModal, setBulkAccessModal] = useState<{
    targetType: "server" | "cascade";
    targetId: string;
    targetLabel: string;
    targetSubtitle?: string;
    action: "enable" | "disable";
  } | null>(null);
  const [bulkScope, setBulkScope] = useState<"all" | "selected">("all");
  const [bulkSelectedIds, setBulkSelectedIds] = useState<string[]>([]);
  const [bulkSearch, setBulkSearch] = useState("");
  const [domainPanelOpen, setDomainPanelOpen] = useState(false);
  const [savingSubDomain, setSavingSubDomain] = useState(false);
  // Decoy site for the unified domain: none | repeat from a server | add new (like on a server)
  const [decoyMode, setDecoyMode] = useState<UnifiedDecoyMode>("none");
  const [decoySourceId, setDecoySourceId] = useState("");
  const [decoyTemplate, setDecoyTemplate] = useState("random");
  const [decoyCustomHtml, setDecoyCustomHtml] = useState("");
  const [decoyHasStoredHtml, setDecoyHasStoredHtml] = useState(false);
  const [decoyPresets, setDecoyPresets] = useState(FALLBACK_DECOY_PRESETS);
  const [tlsEmail, setTlsEmail] = useState("");
  const [issueCertificate, setIssueCertificate] = useState(true);
  const [certificates, setCertificates] = useState<UnifiedCertificateStatus[]>([]);

  // Row menu & confirm delete
  const [openMenu, setOpenMenu] = useState<{
    client: ClientRecord;
    top: number;
    left: number;
    anchorTop: number;
    anchorBottom: number;
  } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ClientRecord | null>(null);
  const menuPortalRef = useRef<HTMLDivElement | null>(null);

  // Misc states
  const [busyClientId, setBusyClientId] = useState<string | null>(null);
  const [polling, setPolling] = useState(false);
  const [syncingAll, setSyncingAll] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeBundle, setActiveBundle] = useState<SubscriptionBundle | null>(null);
  const [activeClientId, setActiveClientId] = useState<string | null>(null);

  useEffect(() => {
    if (!openMenu) return;
    const onMouseDown = (e: MouseEvent) => {
      if (
        menuPortalRef.current &&
        !menuPortalRef.current.contains(e.target as Node)
      ) {
        setOpenMenu(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpenMenu(null);
    };
    const onScroll = (e: Event) => {
      if (menuPortalRef.current && menuPortalRef.current.contains(e.target as Node)) {
        return;
      }
      setOpenMenu(null);
    };
    const onResize = () => setOpenMenu(null);
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [openMenu]);

  useLayoutEffect(() => {
    if (!openMenu || !menuPortalRef.current) return;
    const pad = 12;
    const actualH = menuPortalRef.current.offsetHeight;
    const maxAvail = Math.max(160, window.innerHeight - pad * 2);
    const effectiveH = Math.min(actualH, maxAvail);
    const spaceBelow = window.innerHeight - openMenu.anchorBottom - pad;
    const spaceAbove = openMenu.anchorTop - pad;
    let nextTop: number;
    if (spaceBelow >= effectiveH) {
      nextTop = openMenu.anchorBottom + 6;
    } else if (spaceAbove >= effectiveH) {
      nextTop = openMenu.anchorTop - 6 - effectiveH;
    } else {
      nextTop = Math.max(pad, window.innerHeight - pad - effectiveH);
    }
    nextTop = Math.max(pad, Math.min(nextTop, window.innerHeight - pad - effectiveH));
    if (Math.abs(nextTop - openMenu.top) > 1) {
      setOpenMenu((prev) => (prev ? { ...prev, top: nextTop } : null));
    }
  }, [openMenu?.client.id]);

  const handleToggleRowMenu = (
    client: ClientRecord,
    buttonEl: HTMLButtonElement
  ) => {
    if (openMenu?.client.id === client.id) {
      setOpenMenu(null);
      return;
    }
    const rect = buttonEl.getBoundingClientRect();
    const menuWidth = 248;
    const approxMenuHeight = 460;
    const pad = 12;
    const spaceBelow = window.innerHeight - rect.bottom - pad;
    const spaceAbove = rect.top - pad;
    const left = Math.max(
      pad,
      Math.min(rect.right - menuWidth, window.innerWidth - menuWidth - pad)
    );
    const maxAvail = Math.max(160, window.innerHeight - pad * 2);
    const effH = Math.min(approxMenuHeight, maxAvail);
    const preferredTop =
      spaceBelow >= effH || spaceBelow >= spaceAbove
        ? rect.bottom + 6
        : rect.top - 6 - effH;
    const top = Math.max(pad, Math.min(preferredTop, window.innerHeight - pad - effH));
    setOpenMenu({
      client,
      top,
      left,
      anchorTop: rect.top,
      anchorBottom: rect.bottom,
    });
  };

  const [initialLoading, setInitialLoading] = useState(true);

  const loadClients = useCallback(async () => {
    try {
      const list = await api.listClients();
      setClients(list);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка загрузки клиентов");
    } finally {
      setInitialLoading(false);
    }
  }, []);

  const handlePollStats = useCallback(async () => {
    if (!server || server.tunnel?.state !== "connected") return;
    setPolling(true);
    try {
      await api.pollServerStats(server.id);
      await loadClients();
    } catch {
      // ignore transient poll errors
    } finally {
      setPolling(false);
    }
  }, [server, loadClients]);

  useEffect(() => {
    void loadClients();
    void api
      .listServers()
      .then((list) => {
        setAllServers(list);
        setCreateServerMatrix((prev) =>
          Object.keys(prev).length > 0
            ? prev
            : buildDefaultServerMatrix(list, DEFAULT_PROTOCOLS)
        );
      })
      .catch(() => {
        // ignore if server list fails transiently
      });
    void api
      .listCascades()
      .then((list) => setCascades(list))
      .catch(() => {
        // ignore transient errors
      });
    void api
      .getSubscriptionSettings()
      .then((res) => {
        setUnifiedSubDomain(res.unified_domain || "");
        setMultiServerIds(
          Array.isArray(res.multi_server_ids) ? res.multi_server_ids : null
        );
        setTlsEmail(res.tls_email || "");
        setCertificates(res.certificates || []);
        if ((res.certificates || []).some((item) => item.state === "issued")) {
          setIssueCertificate(false);
        }
        if (res.decoy) {
          setDecoyMode(res.decoy.mode);
          setDecoySourceId(res.decoy.source_server_id || "");
          setDecoyTemplate(res.decoy.template || "random");
          setDecoyHasStoredHtml(Boolean(res.decoy.has_custom_html));
        }
      })
      .catch(() => {
        // ignore transient errors
      });
  }, [loadClients]);

  // Load the preset list from any connected server so it always matches the agent.
  useEffect(() => {
    if (!domainPanelOpen) return;
    void api
      .listCascades()
      .then((list) => setCascades(list))
      .catch(() => {});
    const connected = allServers.find((s) => s.tunnel?.state === "connected");
    if (!connected) return;
    let cancelled = false;
    api
      .getServerDecoy(connected.id)
      .then((d) => {
        if (!cancelled && d.presets?.length) {
          setDecoyPresets(d.presets.map((p) => ({ id: p.id, title: p.title })));
        }
      })
      .catch(() => {
        // keep fallback presets
      });
    return () => {
      cancelled = true;
    };
  }, [domainPanelOpen, allServers]);

  useEffect(() => {
    if (!server || server.tunnel?.state !== "connected") return;
    void handlePollStats();
    const timer = setInterval(() => {
      void loadClients();
    }, 15000);
    return () => clearInterval(timer);
  }, [server, handlePollStats, loadClients]);

  const applySyncFeedback = (
    baseMessage: string,
    sync?: ClientRecord["sync"]
  ) => {
    if (!sync) {
      toast.ok(baseMessage);
      return;
    }
    const syncedNames = sync.synced_servers.map((s) => s.server_name).join(", ");
    const issues: string[] = [];
    if (sync.skipped_offline.length > 0) {
      issues.push(
        `не применено на офлайн-узлах (${sync.skipped_offline.join(", ")} — применится после подключения)`
      );
    }
    if (sync.errors.length > 0) {
      issues.push(
        `ошибки синхронизации: ${sync.errors.map((e) => `${e.server_name}: ${e.error}`).join("; ")}`
      );
    }
    const nodeWarnings = sync.warnings ?? [];
    if (nodeWarnings.length > 0) {
      issues.push(
        `требует внимания на узле: ${nodeWarnings.map((w) => `${w.server_name}: ${w.warning}`).join("; ")}`
      );
    }
    if (issues.length > 0) {
      const syncedPart =
        sync.synced_count > 0 ? ` Синхронизировано: ${syncedNames}.` : "";
      toast.ok(`${baseMessage} Сохранено на Mac.${syncedPart}`);
      const warnMsg = `Внимание: ${issues.join("; ")}.`;
      setError(warnMsg);
      toast.warn(warnMsg);
    } else if (sync.synced_count > 0) {
      toast.ok(`${baseMessage} Синхронизировано: ${syncedNames}.`);
    } else {
      toast.ok(baseMessage);
    }
  };

  const handleSaveUnifiedDomain = async (e: React.FormEvent) => {
    e.preventDefault();
    const hasDomain = unifiedSubDomain.trim().length > 0;
    if (hasDomain && decoyMode === "none") {
      const msg =
        "Для единого адреса выберите заглушку: повторить с сервера или добавить новую.";
      setError(msg);
      toast.warn(msg);
      return;
    }
    if (hasDomain && decoyMode === "clone" && !decoySourceId) {
      const msg = "Выберите сервер, с которого повторить заглушку.";
      setError(msg);
      toast.warn(msg);
      return;
    }
    if (
      hasDomain &&
      decoyMode === "new" &&
      decoyTemplate === "custom" &&
      !decoyCustomHtml.trim() &&
      !decoyHasStoredHtml
    ) {
      const msg = "Для «Свой HTML» вставьте код страницы или загрузите .html.";
      setError(msg);
      toast.warn(msg);
      return;
    }
    setSavingSubDomain(true);
    setError(null);
    try {
      const decoyPayload: UnifiedDecoyPayload = {
        mode: hasDomain ? decoyMode : "none",
        source_server_id: decoyMode === "clone" ? decoySourceId : "",
        template: decoyTemplate,
        custom_html: decoyTemplate === "custom" ? decoyCustomHtml : "",
      };
      const effectiveMultiIds =
        multiServerIds !== null
          ? multiServerIds
          : allServers.map((s) => s.id);
      const res = await api.updateSubscriptionSettings(
        unifiedSubDomain,
        decoyPayload,
        {
          tls_email: tlsEmail.trim(),
          issue_certificate: hasDomain && issueCertificate,
        },
        allServers.length > 0 ? effectiveMultiIds : undefined
      );
      setUnifiedSubDomain(res.unified_domain);
      setMultiServerIds(
        Array.isArray(res.multi_server_ids) ? res.multi_server_ids : null
      );
      setTlsEmail(res.tls_email || "");
      setCertificates(res.certificates || []);
      if ((res.certificates || []).some((item) => item.state === "issued")) {
        setIssueCertificate(false);
      }
      setDecoyMode(res.decoy.config.mode);
      setDecoySourceId(res.decoy.config.source_server_id || "");
      setDecoyTemplate(res.decoy.config.template || "random");
      setDecoyHasStoredHtml(Boolean(res.decoy.config.has_custom_html));
      setDecoyCustomHtml("");
      toast.ok(
        res.unified_domain
          ? `Единый домен подписок: https://${res.unified_domain}/sub/<token> (обновлено VPS: ${res.republished_servers}).`
          : `Единый домен сброшен — используется домен выбранного сервера (обновлено VPS: ${res.republished_servers}).`
      );

      const d = res.decoy;
      const problems: string[] = [];
      if (d.error) problems.push(d.error);
      if (d.failed.length > 0) {
        problems.push(
          `не применено: ${d.failed.map((f) => `${f.server_name} (${f.error})`).join("; ")}`
        );
      }
      if (d.active && d.skipped_offline.length > 0) {
        problems.push(
          `офлайн-узлы получат заглушку после подключения: ${d.skipped_offline.join(", ")}`
        );
      }
      const tls = res.tls;
      if (tls?.requested) {
        if (tls.issued.length > 0) {
          toast.ok(
            `Сертификат единого домена выпущен: ${tls.issued.map((item) => item.server_name).join(", ")}.`
          );
        }
        if (tls.failed.length > 0) {
          problems.push(
            `сертификат не выпущен: ${tls.failed.map((item) => `${item.server_name} (${item.error})`).join("; ")}`
          );
        }
        if (tls.skipped_offline.length > 0) {
          problems.push(
            `сертификат не запрошен на офлайн-узлах: ${tls.skipped_offline.join(", ")}`
          );
        }
      }
      if (d.active && d.applied.length > 0) {
        toast.ok(`Заглушка единого домена применена: ${d.applied.join(", ")}.`);
      } else if (d.active && problems.length === 0) {
        toast.ok("Заглушка единого домена уже актуальна на подключённых VPS.");
      }
      if (problems.length > 0) {
        const warnMsg = `Заглушка единого домена: ${problems.join(" · ")}`;
        setError(warnMsg);
        toast.warn(warnMsg);
        return; // keep the panel open so the problem stays visible
      }
      setDomainPanelOpen(false);
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : "Не удалось сохранить единый домен подписок";
      setError(msg);
      toast.err(msg);
    } finally {
      setSavingSubDomain(false);
    }
  };

  const showMultiNotice = (msg: string) => {
    setMultiSelectionNotice(msg);
    if (multiNoticeTimerRef.current !== null) {
      window.clearTimeout(multiNoticeTimerRef.current);
    }
    multiNoticeTimerRef.current = window.setTimeout(() => {
      setMultiSelectionNotice(null);
      multiNoticeTimerRef.current = null;
    }, 5500);
  };

  const clientHasTargetEnabled = (
    c: ClientRecord,
    targetType: "server" | "cascade",
    targetId: string
  ): boolean => {
    if (targetType === "cascade") {
      return getClientCascadeProtocols(c, targetId).includes("vless_xhttp");
    }
    const srvMap = c.server_protocols ?? {};
    const hasCustomServers = allServers.some((s) =>
      Object.prototype.hasOwnProperty.call(srvMap, s.id)
    );
    if (hasCustomServers) {
      return (srvMap[targetId] ?? []).length > 0;
    }
    return (c.enabled_protocols ?? DEFAULT_PROTOCOLS).length > 0;
  };

  const openBulkAccessModal = (params: {
    targetType: "server" | "cascade";
    targetId: string;
    targetLabel: string;
    targetSubtitle?: string;
    action: "enable" | "disable";
  }) => {
    setBulkAccessModal(params);
    setBulkScope("all");
    setBulkSearch("");
    if (params.action === "disable") {
      setBulkSelectedIds(
        clients
          .filter((c) =>
            clientHasTargetEnabled(c, params.targetType, params.targetId)
          )
          .map((c) => c.id)
      );
    } else {
      setBulkSelectedIds(clients.map((c) => c.id));
    }
  };

  const handleToggleMultiServer = (srvItem: ServerItem) => {
    const base = multiServerIds ?? allServers.map((s) => s.id);
    const wasChecked = base.includes(srvItem.id);
    openBulkAccessModal({
      targetType: "server",
      targetId: srvItem.id,
      targetLabel: srvItem.name,
      targetSubtitle: srvItem.domain || srvItem.host || "",
      action: wasChecked ? "disable" : "enable",
    });
  };

  const handleToggleCascadeInMulti = (item: CascadeItem) => {
    const label =
      item.subscription_label.trim() || `${item.exit_server_name} · Каскад`;
    openBulkAccessModal({
      targetType: "cascade",
      targetId: item.id,
      targetLabel: label,
      targetSubtitle: `${item.entry_server_name} → ${item.exit_server_name}`,
      action: item.publish_in_subscription ? "disable" : "enable",
    });
  };

  const handleApplyBulkAccess = async () => {
    if (!bulkAccessModal) return;
    if (bulkScope === "selected" && bulkSelectedIds.length === 0) {
      toast.warn("Отметьте хотя бы одного пользователя.");
      return;
    }
    setSavingMultiSelection(true);
    try {
      const res = await api.bulkUpdateClientAccess({
        target_type: bulkAccessModal.targetType,
        target_id: bulkAccessModal.targetId,
        action: bulkAccessModal.action,
        scope: bulkScope,
        client_ids: bulkScope === "selected" ? bulkSelectedIds : [],
      });
      if (Array.isArray(res.multi_server_ids)) {
        setMultiServerIds(res.multi_server_ids);
      }
      if (res.cascade) {
        const updatedCascade = res.cascade;
        setCascades((prev) =>
          prev.map((c) => (c.id === updatedCascade.id ? updatedCascade : c))
        );
      }
      const syncedCnt = res.sync?.synced_count ?? 0;
      const scopeTxt =
        bulkScope === "all"
          ? `для всех (${res.total_clients})`
          : `выборочно (${res.affected_clients} из ${res.total_clients})`;
      const verb =
        bulkAccessModal.action === "enable" ? "включён" : "исключён";
      const msg = `«${bulkAccessModal.targetLabel}» ${verb} ${scopeTxt} · обновлено VPS: ${syncedCnt}`;
      showMultiNotice(msg);
      toast.ok(msg);
      setBulkAccessModal(null);
      await loadClients();
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : "Не удалось обновить доступ в мультиподписке";
      toast.err(msg);
    } finally {
      setSavingMultiSelection(false);
    }
  };

  const handleCreate = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!name.trim()) {
      toast.warn("Укажите имя клиента.");
      return;
    }
    const serverProtocolsPayload: Record<string, ClientProtocol[]> = {};
    let effectiveProtocols: ClientProtocol[] = [...createProtocols];
    if (createMultiServer && (allServers.length > 0 || cascades.length > 0)) {
      const union = new Set<ClientProtocol>();
      for (const srv of allServers) {
        const row = createServerMatrix[srv.id] ?? [...createProtocols];
        serverProtocolsPayload[srv.id] = row;
        for (const p of row) union.add(p);
      }
      for (const c of cascades) {
        const cKey = cascadeMatrixKey(c.id);
        const defaultCascadeProtos: ClientProtocol[] = createProtocols.includes(
          "vless_xhttp"
        )
          ? ["vless_xhttp"]
          : [];
        const cRow = (createServerMatrix[cKey] ?? defaultCascadeProtos).filter(
          (p): p is ClientProtocol => p === "vless_xhttp" || p === "vless_vision"
        );
        serverProtocolsPayload[cKey] = cRow;
        for (const p of cRow) union.add(p);
      }
      effectiveProtocols = Array.from(union);
    }
    if (effectiveProtocols.length === 0) {
      toast.warn("Выберите хотя бы один протокол для клиента.");
      return;
    }
    setCreating(true);
    setError(null);
    try {
      const created = await api.createClient({
        name: name.trim(),
        tg_id: tgId.trim() || null,
        duration_days: Number(durationDays) || 0,
        traffic_limit_gb: Number(limitGb) || 0,
        max_devices: Number(maxDevices) || 0,
        enabled_protocols: effectiveProtocols,
        multi_server_enabled: createMultiServer,
        server_protocols: serverProtocolsPayload,
        payment_note: paymentNote.trim(),
      });
      setName("");
      setTgId("");
      setMaxDevices("0");
      setPaymentNote("");
      setCreateProtocols([...DEFAULT_PROTOCOLS]);
      setCreateMultiServer(true);
      setCreateServerMatrix(
        buildDefaultServerMatrix(allServers, DEFAULT_PROTOCOLS, cascades)
      );
      setCreateDrawerOpen(false);
      applySyncFeedback(`Клиент «${created.name}» создан.`, created.sync);
      await loadClients();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось создать клиента";
      setError(msg);
      toast.err(msg);
    } finally {
      setCreating(false);
    }
  };

  const openProtocolEditor = (client: ClientRecord) => {
    const base =
      client.enabled_protocols && client.enabled_protocols.length > 0
        ? [...client.enabled_protocols]
        : [...DEFAULT_PROTOCOLS];
    const multi = client.multi_server_enabled ?? true;
    const existingMap = client.server_protocols ?? {};
    const hasCustomServerMatrix = allServers.some((srv) =>
      Object.prototype.hasOwnProperty.call(existingMap, srv.id)
    );
    const nextMatrix: Record<string, ClientProtocol[]> = {};
    for (const srv of allServers) {
      nextMatrix[srv.id] = hasCustomServerMatrix
        ? [...(existingMap[srv.id] ?? [])]
        : [...base];
    }
    for (const c of cascades) {
      nextMatrix[cascadeMatrixKey(c.id)] = getClientCascadeProtocols(
        client,
        c.id
      );
    }
    setEditProtocols(base);
    setEditMultiServer(multi);
    setEditServerMatrix(nextMatrix);
    setEditingProtoClient(client);
  };

  const handleSaveClientProtocols = async () => {
    if (!editingProtoClient) return;
    const serverProtocolsPayload: Record<string, ClientProtocol[]> = {};
    let effectiveProtocols: ClientProtocol[] = [...editProtocols];
    if (editMultiServer && (allServers.length > 0 || cascades.length > 0)) {
      const union = new Set<ClientProtocol>();
      for (const srv of allServers) {
        const row = editServerMatrix[srv.id] ?? [];
        serverProtocolsPayload[srv.id] = row;
        for (const p of row) union.add(p);
      }
      for (const c of cascades) {
        const cKey = cascadeMatrixKey(c.id);
        const cRow = (editServerMatrix[cKey] ?? []).filter(
          (p): p is ClientProtocol => p === "vless_xhttp" || p === "vless_vision"
        );
        serverProtocolsPayload[cKey] = cRow;
        for (const p of cRow) union.add(p);
      }
      effectiveProtocols = Array.from(union);
    }
    setSavingProtos(true);
    setError(null);
    try {
      const updated = await api.updateClient(editingProtoClient.id, {
        enabled_protocols: effectiveProtocols,
        multi_server_enabled: editMultiServer,
        server_protocols: serverProtocolsPayload,
      });
      applySyncFeedback(
        `Протоколы для ${editingProtoClient.name} обновлены.`,
        updated.sync
      );
      setEditingProtoClient(null);
      await loadClients();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось сохранить протоколы";
      setError(msg);
      toast.err(msg);
    } finally {
      setSavingProtos(false);
    }
  };

  const handleRenew = async (client: ClientRecord, days: number | null) => {
    if (busyClientId === client.id) return;
    setBusyClientId(client.id);
    setError(null);
    try {
      const updated = await api.renewClient(client.id, {
        add_days: days,
        set_unlimited_time: days === null,
        reset_traffic: client.status === "quota_exceeded",
        enable_client: true,
        payment_note: "",
      });
      applySyncFeedback(
        days
          ? `Клиент ${client.name} продлён на +${days} дн.`
          : `Для ${client.name} установлен бессрочный доступ.`,
        updated.sync
      );
      await loadClients();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка продления";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleResetTraffic = async (client: ClientRecord) => {
    if (busyClientId === client.id) return;
    setBusyClientId(client.id);
    setError(null);
    try {
      const updated = await api.renewClient(client.id, {
        add_days: null,
        set_unlimited_time: false,
        reset_traffic: true,
        enable_client: true,
        payment_note: "",
      });
      applySyncFeedback(
        `Трафик клиента ${client.name} сброшен, доступ активен.`,
        updated.sync
      );
      await loadClients();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка сброса трафика";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleCycleTrafficLimit = async (client: ClientRecord) => {
    if (busyClientId === client.id) return;
    setBusyClientId(client.id);
    setError(null);
    const steps = [0, 50, 100, 250, 500, 1000];
    const currentGb =
      client.traffic_limit_bytes > 0
        ? Math.round(client.traffic_limit_bytes / (1024 ** 3))
        : 0;
    const idx = steps.indexOf(currentGb);
    const nextGb = idx >= 0 ? steps[(idx + 1) % steps.length] : 100;
    try {
      const updated = await api.renewClient(client.id, {
        add_days: null,
        set_unlimited_time: false,
        traffic_limit_gb: nextGb,
        enable_client: true,
        payment_note: "",
      });
      applySyncFeedback(
        nextGb > 0
          ? `Для ${client.name} установлен лимит трафика: ${nextGb} ГБ.`
          : `Для ${client.name} снят лимит трафика (∞).`,
        updated.sync
      );
      await loadClients();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка смены лимита трафика";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleCycleDevices = async (client: ClientRecord) => {
    if (busyClientId === client.id) return;
    setBusyClientId(client.id);
    const steps = [0, 1, 2, 3, 5];
    const current = client.max_devices ?? 0;
    const idx = steps.indexOf(current);
    const next = steps[(idx + 1) % steps.length];
    setError(null);
    try {
      const updated = await api.updateClient(client.id, { max_devices: next });
      applySyncFeedback(
        next > 0
          ? `Для ${client.name} установлен лимит устройств: до ${next}.`
          : `Для ${client.name} снят лимит устройств (∞).`,
        updated.sync
      );
      await loadClients();
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Ошибка смены лимита устройств";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleToggleWarp = async (client: ClientRecord) => {
    if (busyClientId === client.id) return;
    setBusyClientId(client.id);
    setError(null);
    try {
      const updated = await api.updateClient(client.id, {
        use_warp: !client.use_warp,
      });
      applySyncFeedback(
        !client.use_warp
          ? `Cloudflare WARP включён для ${client.name}.`
          : `Cloudflare WARP отключён для ${client.name}.`,
        updated.sync
      );
      await loadClients();
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Не удалось переключить WARP";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleToggleEnabled = async (client: ClientRecord) => {
    if (busyClientId === client.id) return;
    setBusyClientId(client.id);
    setError(null);
    try {
      const updated = await api.updateClient(client.id, {
        enabled: !client.enabled,
      });
      applySyncFeedback(
        !client.enabled
          ? `Доступ для ${client.name} включён.`
          : `Доступ для ${client.name} отключён.`,
        updated.sync
      );
      await loadClients();
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Не удалось изменить статус";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    const target = deleteTarget;
    setBusyClientId(target.id);
    setError(null);
    try {
      const res = await api.deleteClient(target.id);
      setDeleteTarget(null);
      applySyncFeedback(`Клиент «${target.name}» удалён.`, res.sync);
      await loadClients();
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Не удалось удалить клиента";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusyClientId(null);
    }
  };

  const handleSyncAll = async () => {
    setSyncingAll(true);
    setError(null);
    try {
      const res = await api.syncAllServers();
      const syncedNames = res.synced_servers.map((s) => s.server_name).join(", ");
      const skipped =
        res.skipped_offline.length > 0
          ? ` Пропущены (туннель закрыт): ${res.skipped_offline.join(", ")}.`
          : "";
      toast.ok(
        res.synced_count > 0
          ? `Синхронизировано серверов: ${res.synced_count} (${syncedNames}).${skipped}`
          : `Нет подключённых серверов для синхронизации.${skipped}`
      );
      if (res.errors.length > 0) {
        const errText = res.errors
          .map((e) => `${e.server_name}: ${e.error}`)
          .join("; ");
        setError(errText);
        toast.err(errText);
      }
      const nodeWarnings = res.warnings ?? [];
      if (nodeWarnings.length > 0) {
        const warnText = `Требует внимания на узле: ${nodeWarnings
          .map((w) => `${w.server_name}: ${w.warning}`)
          .join("; ")}`;
        setError(warnText);
        toast.warn(warnText);
      }
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Ошибка синхронизации серверов";
      setError(msg);
      toast.err(msg);
    } finally {
      setSyncingAll(false);
    }
  };

  const handleExport = async (client: ClientRecord) => {
    setError(null);
    try {
      const bundle = await api.exportClient(client.id, server?.id ?? null);
      setActiveClientId(client.id);
      setActiveBundle(bundle);
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Ошибка формирования экспорта";
      setError(msg);
      toast.err(msg);
    }
  };

  const onlineCount = clients.filter((c) => c.online).length;
  const filtered = clients.filter((c) => {
    const matchesSearch =
      c.name.toLowerCase().includes(search.toLowerCase()) ||
      (c.tg_id ?? "").includes(search) ||
      c.payment_note.toLowerCase().includes(search.toLowerCase());
    if (!matchesSearch) return false;
    if (statusFilter === "active") return c.status === "active";
    if (statusFilter === "expired")
      return c.status === "expired" || c.status === "quota_exceeded";
    if (statusFilter === "disabled") return c.status === "disabled";
    return true;
  });

  const filterTabs: Array<{ id: StatusFilter; label: string }> = [
    { id: "all", label: "Все" },
    { id: "active", label: "Активные" },
    { id: "expired", label: "Истёкшие / лимит" },
    { id: "disabled", label: "Отключённые" },
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Клиенты всех серверов"
        badge={
          <div className="flex items-center gap-2">
            <Badge tone="neutral">{clients.length} всего</Badge>
            {onlineCount > 0 && (
              <Badge tone="accent" dot>
                {onlineCount} онлайн
              </Badge>
            )}
          </div>
        }
        meta="Список общий. Трафик считается на каждом узле отдельно, панель складывает его, пока узлы на связи. Лимит устройств уходит в подписку, сервер его не проверяет."
        actions={
          <>
            <Button
              variant="ghost"
              size="md"
              onClick={() => setDomainPanelOpen((v) => !v)}
              title="Настроить единый домен и серверы в мультиподписке"
            >
              <Globe className="h-4 w-4 text-[var(--text-muted)]" />
              {unifiedSubDomain ? (
                <span className="font-mono text-xs">{unifiedSubDomain}</span>
              ) : (
                "Мультиподписка"
              )}
              {allServers.length > 0 && multiServerIds !== null && (
                <Badge tone={multiServerIds.length > 0 ? "accent" : "warn"}>
                  {multiServerIds.length}/{allServers.length} VPS
                </Badge>
              )}
              {cascades.filter((c) => c.enabled && c.status === "active" && c.publish_in_subscription).length > 0 && (
                <Badge tone="accent">
                  +{cascades.filter((c) => c.enabled && c.status === "active" && c.publish_in_subscription).length} каскад
                </Badge>
              )}
              {certificates.some((item) => item.state === "issued") && (
                <Badge tone="ok">сертификат выпущен</Badge>
              )}
            </Button>

            {server?.tunnel?.state === "connected" && (
              <Button
                variant="ghost"
                size="icon"
                disabled={polling}
                onClick={() => void handlePollStats()}
                title="Обновить статистику трафика"
                aria-label="Обновить статистику трафика"
              >
                <RefreshCw className={`h-4 w-4 ${polling ? "animate-spin" : ""}`} />
              </Button>
            )}

            <Button
              variant="secondary"
              size="md"
              disabled={syncingAll}
              onClick={() => setConfirmSyncAll(true)}
            >
              <RefreshCw
                className={`h-4 w-4 ${syncingAll ? "animate-spin" : ""}`}
              />
              {syncingAll ? "Синхронизация..." : "Синк всех VPS"}
            </Button>

            <Button
              variant="primary"
              size="md"
              onClick={() => setCreateDrawerOpen(true)}
            >
              <UserPlus className="h-4 w-4" />
              Добавить клиента
            </Button>
          </>
        }
      />

      {domainPanelOpen && (
        <Card padding="sm">
          <form
            onSubmit={handleSaveUnifiedDomain}
            className="space-y-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0 flex-1">
                <div className="text-sm font-medium text-[var(--text)]">
                  Единый домен подписок
                </div>
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                  Если указать общий домен (например{" "}
                  <span className="font-mono text-[var(--text-secondary)]">
                    sub.example.com
                  </span>
                  ), все ссылки подписок будут выдаваться на него. Оставьте пустым,
                  чтобы использовать домен выбранного сервера.
                </p>
              </div>
              <div className="flex items-center gap-2">
              <input
                value={unifiedSubDomain}
                onChange={(e) => setUnifiedSubDomain(e.target.value)}
                placeholder="sub.example.com"
                className={`${INPUT_CLASS} w-60 font-mono`}
              />
              <Button type="submit" variant="primary" disabled={savingSubDomain}>
                {savingSubDomain
                  ? issueCertificate && unifiedSubDomain.trim()
                    ? "Выпускаю сертификат..."
                    : "Сохраняю..."
                  : "Сохранить"}
              </Button>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setDomainPanelOpen(false)}
                aria-label="Закрыть настройку домена"
              >
                <X className="h-4 w-4" />
              </Button>
              </div>
            </div>
            {(allServers.length > 0 || cascades.length > 0) && (
              <div className="space-y-3 border-t border-[var(--border)] pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-medium text-[var(--text)]">
                      Серверы и каскады в мультиподписке
                    </div>
                    <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                      Переключение галочки применяется сразу и автоматически обновляет подписки клиентов на подключённых VPS.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {savingMultiSelection && (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-1 text-xs font-medium text-[var(--accent)]">
                        <RefreshCw className="h-3 w-3 animate-spin" />
                        Применяю и обновляю подписки...
                      </span>
                    )}
                    {!savingMultiSelection && multiSelectionNotice && (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-2.5 py-1 text-xs font-medium text-emerald-600 dark:text-emerald-400">
                        <Check className="h-3.5 w-3.5 shrink-0" />
                        Применено: {multiSelectionNotice}
                      </span>
                    )}
                    <span className="font-mono text-xs text-[var(--text-muted)]">
                      {(multiServerIds ?? allServers.map((s) => s.id)).length}/{allServers.length} VPS
                      {cascades.length > 0 &&
                        ` · ${cascades.filter((c) => c.publish_in_subscription && c.status === "active").length}/${cascades.length} каскад.`}
                    </span>
                  </div>
                </div>

                {allServers.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {allServers.map((srvItem) => {
                      const activeList = multiServerIds ?? allServers.map((s) => s.id);
                      const checked = activeList.includes(srvItem.id);
                      return (
                        <label
                          key={srvItem.id}
                          className={`flex cursor-pointer items-center gap-2 rounded-[var(--radius-md)] border px-3 py-2 text-xs transition ${
                            savingMultiSelection ? "opacity-75" : ""
                          } ${
                            checked
                              ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
                              : "border-[var(--border)] bg-[var(--bg)] text-[var(--text-muted)] hover:border-[var(--border-strong)]"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={savingMultiSelection}
                            onChange={() => void handleToggleMultiServer(srvItem)}
                            className="accent-[var(--accent)]"
                          />
                          <span className="font-medium">{srvItem.name}</span>
                          {srvItem.domain && (
                            <span className="font-mono text-[11px] opacity-75">
                              {srvItem.domain}
                            </span>
                          )}
                        </label>
                      );
                    })}
                  </div>
                )}

                {cascades.length > 0 && (
                  <div className="space-y-1.5 pt-1">
                    <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--text-muted)]">
                      <GitBranch className="h-3.5 w-3.5 text-sky-500" />
                      <span>Каскадные профили в мультиподписке</span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {cascades.map((cItem) => {
                        const checked = Boolean(cItem.publish_in_subscription);
                        const label =
                          cItem.subscription_label.trim() ||
                          `${cItem.exit_server_name} · Каскад`;
                        const isLive = cItem.enabled && cItem.status === "active";
                        return (
                          <label
                            key={cItem.id}
                            className={`flex cursor-pointer items-center gap-2 rounded-[var(--radius-md)] border px-3 py-2 text-xs transition ${
                              savingMultiSelection ? "opacity-75" : ""
                            } ${
                              checked
                                ? "border-sky-500/45 bg-sky-500/10 text-[var(--text)]"
                                : "border-[var(--border)] bg-[var(--bg)] text-[var(--text-muted)] hover:border-[var(--border-strong)]"
                            }`}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              disabled={savingMultiSelection}
                              onChange={() => void handleToggleCascadeInMulti(cItem)}
                              className="accent-sky-500"
                            />
                            <span className="rounded bg-sky-500/18 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-600 dark:text-sky-300">
                              Каскад
                            </span>
                            {cItem.entry_failover_active && (
                              <span className="rounded bg-amber-500/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-600 dark:text-amber-300">
                                Резерв
                              </span>
                            )}
                            {!isLive && (
                              <span className="rounded bg-zinc-500/15 px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">
                                Не применён
                              </span>
                            )}
                            <span className="font-medium">{label}</span>
                            <span className="font-mono text-[11px] opacity-75">
                              ({cItem.entry_server_name} → {cItem.exit_server_name})
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
            {unifiedSubDomain.trim() && (
              <fieldset className="space-y-3 border-t border-[var(--border)] pt-3">
                <legend className="text-sm font-medium text-[var(--text)]">
                  Сертификат единого домена
                </legend>
                <p className="text-xs text-[var(--text-muted)]">
                  Браузер открывает этот адрес по HTTPS. Сертификат выпускается
                  отдельно и не меняет домен и SNI самого сервера. A-запись должна
                  указывать на VPS, порт 80 открыт.
                </p>
                {certificates.length > 0 && (
                  <div className="space-y-1 text-sm text-[var(--text)]">
                    {certificates.map((item) => (
                      <div key={item.server_id}>{certificateLine(item)}</div>
                    ))}
                    {certificates.some((item) => item.state === "issued") && (
                      <p className="text-xs text-[var(--text-muted)]">
                        Повторно выпускать не нужно.
                      </p>
                    )}
                  </div>
                )}
                <label className="block space-y-1" htmlFor="unified-tls-email">
                  <span className="text-xs text-[var(--text-muted)]">
                    Почта для Let&apos;s Encrypt, необязательно
                  </span>
                  <input
                    id="unified-tls-email"
                    type="email"
                    autoComplete="email"
                    value={tlsEmail}
                    onChange={(e) => setTlsEmail(e.target.value)}
                    placeholder="admin@example.com"
                    className={`${INPUT_CLASS} max-w-sm font-mono`}
                  />
                </label>
                <label className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
                  <input
                    id="unified-issue-certificate"
                    type="checkbox"
                    checked={issueCertificate}
                    onChange={(e) => setIssueCertificate(e.target.checked)}
                  />
                  {certificates.some((item) => item.state === "issued")
                    ? "Выпустить заново"
                    : "Выпустить сертификат Let's Encrypt"}
                </label>
              </fieldset>
            )}
            {unifiedSubDomain.trim() && (
              <UnifiedDecoyFields
                mode={decoyMode}
                sourceId={decoySourceId}
                template={decoyTemplate}
                customHtml={decoyCustomHtml}
                hasStoredHtml={decoyHasStoredHtml}
                presets={decoyPresets}
                servers={allServers}
                onMode={setDecoyMode}
                onSource={setDecoySourceId}
                onTemplate={setDecoyTemplate}
                onCustomHtml={setDecoyCustomHtml}
              />
            )}
          </form>
        </Card>
      )}

      {error && (
        <div className="flex items-start justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--err-border)] bg-[var(--err-soft)] px-4 py-3 text-sm text-[var(--err)]">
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

      <Card padding="none" className="overflow-visible">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative w-72">
              <Search className="pointer-events-none absolute top-3 left-3 h-4 w-4 text-[var(--text-muted)]" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Поиск по имени, tg_id или заметке..."
                className="h-10 w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] pr-3 pl-9 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent)]"
              />
            </div>

            <div className="flex items-center gap-1 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] p-1">
              {filterTabs.map((t) => {
                const active = statusFilter === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setStatusFilter(t.id)}
                    className={`rounded-[var(--radius-sm)] px-2.5 py-1 text-xs font-medium transition-colors ${
                      active
                        ? "bg-[var(--surface-elevated)] text-[var(--text)] shadow-xs"
                        : "text-[var(--text-muted)] hover:text-[var(--text)]"
                    }`}
                  >
                    {t.label}
                  </button>
                );
              })}
            </div>
          </div>

          <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
            Показано: {filtered.length} из {clients.length}
          </span>
        </div>

        {initialLoading && clients.length === 0 ? (
          <div className="space-y-3 p-6">
            {[0, 1, 2].map((i) => (
              <div key={i} className="flex items-center justify-between gap-4">
                <Skeleton className="h-5 w-40" />
                <Skeleton className="h-5 w-24" />
                <Skeleton className="h-5 w-32" />
                <Skeleton className="h-8 w-20" />
              </div>
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<Users className="h-5 w-5" />}
              title={
                clients.length === 0
                  ? "Клиентов пока нет"
                  : "По фильтру ничего не найдено"
              }
              description={
                clients.length === 0
                  ? "Создайте первый доступ — панель автоматически сгенерирует мультиподписку, QR-код и конфиги для Happ, Hiddify и Keenetic."
                  : "Попробуйте изменить поисковый запрос или сбросить фильтр статуса."
              }
              action={
                clients.length === 0 ? (
                  <Button
                    variant="primary"
                    onClick={() => setCreateDrawerOpen(true)}
                  >
                    <UserPlus className="h-4 w-4" />
                    Добавить первого клиента
                  </Button>
                ) : (
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setSearch("");
                      setStatusFilter("all");
                    }}
                  >
                    Сбросить фильтры
                  </Button>
                )
              }
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-[var(--border)] bg-[var(--surface-elevated)]/40 text-xs font-medium text-[var(--text-muted)] uppercase">
                  <th className="px-5 py-3">Клиент</th>
                  <th className="px-4 py-3">Статус</th>
                  <th className="px-4 py-3">Срок</th>
                  <th className="px-4 py-3">Трафик узла / лимит</th>
                  <th className="px-4 py-3">Опции</th>
                  <th className="px-5 py-3 text-right">Действия</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border)]">
                {filtered.map((client) => {
                  const status = clientStatusMeta(client);
                  const isBusy = busyClientId === client.id;
                  const menuIsOpen = openMenu?.client.id === client.id;
                  return (
                    <tr
                      key={client.id}
                      className="transition-colors hover:bg-[var(--surface-hover)]/45"
                    >
                      <td className="px-5 py-3.5">
                        <div className="font-semibold text-[var(--text)]">
                          {client.name}
                        </div>
                        <div className="font-mono-tabular mt-0.5 text-xs text-[var(--text-muted)]">
                          {client.tg_id ? `tg:${client.tg_id}` : "без tg_id"}
                          {client.payment_note ? ` · ${client.payment_note}` : ""}
                        </div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-1">
                          <span className="rounded bg-[var(--surface-elevated)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--text-secondary)]">
                            {client.multi_server_enabled === false
                              ? "1 VPS"
                              : "Мульти"}
                          </span>
                          {(client.enabled_protocols ?? DEFAULT_PROTOCOLS).map(
                            (pid) => {
                              const meta = PROTOCOL_OPTIONS.find(
                                (o) => o.id === pid
                              );
                              return (
                                <span
                                  key={pid}
                                  className="rounded border border-[var(--accent-border)] bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--accent)]"
                                >
                                  {meta?.short ?? pid}
                                </span>
                              );
                            }
                          )}
                          {client.multi_server_enabled !== false &&
                            cascades
                              .filter(
                                (c) =>
                                  c.enabled &&
                                  c.status === "active" &&
                                  c.publish_in_subscription &&
                                  getClientCascadeProtocols(client, c.id).includes(
                                    "vless_xhttp"
                                  )
                              )
                              .map((c) => {
                                const cLabel =
                                  c.subscription_label.trim() ||
                                  `${c.exit_server_name} · Каскад`;
                                return (
                                  <span
                                    key={c.id}
                                    title={`Каскад: ${c.entry_server_name} → ${c.exit_server_name}`}
                                    className="rounded border border-sky-500/40 bg-sky-500/12 px-1.5 py-0.5 font-mono text-[11px] font-medium text-sky-600 dark:text-sky-300"
                                  >
                                    ⚡ {cLabel}
                                  </span>
                                );
                              })}
                        </div>
                      </td>

                      <td className="px-4 py-3.5 align-middle">
                        <Badge tone={status.tone} dot>
                          {status.label}
                        </Badge>
                      </td>

                      <td className="font-mono-tabular px-4 py-3.5 align-middle text-sm text-[var(--text)]">
                        {client.expires_at === null
                          ? "Бессрочно"
                          : `${client.days_left ?? 0} дн.`}
                      </td>

                      <td className="px-4 py-3.5 align-middle">
                        <div className="font-mono-tabular text-sm font-medium text-[var(--text)]">
                          {formatBytes(client.traffic_total_bytes)}
                          <span className="text-[var(--text-muted)]">
                            {client.traffic_limit_bytes > 0
                              ? ` / ${formatBytes(client.traffic_limit_bytes)}`
                              : " / ∞"}
                          </span>
                        </div>
                        <div className="font-mono-tabular text-xs text-[var(--text-muted)]">
                          ↑ {formatBytes(client.traffic_up_bytes)} · ↓{" "}
                          {formatBytes(client.traffic_down_bytes)}
                        </div>
                        {client.traffic_percent !== null && (
                          <MetricBar
                            value={client.traffic_percent}
                            height="sm"
                            className="mt-1.5 w-32"
                          />
                        )}
                      </td>

                      <td className="px-4 py-3.5 align-middle">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge
                            tone={(client.max_devices ?? 0) > 0 ? "accent" : "neutral"}
                          >
                            {(client.max_devices ?? 0) > 0
                              ? `≤${client.max_devices} устр.`
                              : "∞ устр."}
                          </Badge>
                          {client.use_warp && <Badge tone="warn">WARP</Badge>}
                        </div>
                      </td>

                      <td className="px-5 py-3.5 text-right align-middle">
                        <div className="inline-flex items-center justify-end gap-1.5">
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => void handleExport(client)}
                          >
                            <QrCode className="h-3.5 w-3.5" />
                            QR / XKeen
                          </Button>

                          <Button
                            variant="ghost"
                            size="icon"
                            disabled={isBusy}
                            onClick={(e) =>
                              handleToggleRowMenu(client, e.currentTarget)
                            }
                            aria-haspopup="menu"
                            aria-expanded={menuIsOpen}
                            aria-label={`Действия для ${client.name}`}
                            className="h-8.5 w-8.5"
                          >
                            <MoreHorizontal className="h-4 w-4" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {openMenu &&
        createPortal(
          <div
            ref={menuPortalRef}
            role="menu"
            style={{
              position: "fixed",
              top: openMenu.top,
              left: openMenu.left,
              width: 248,
              maxHeight: "calc(100vh - 24px)",
            }}
            className="z-50 overflow-y-auto rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface-elevated)] p-1.5 text-left shadow-[var(--shadow-popover)]"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleRenew(c, 30);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <CalendarPlus className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Продлить +30 дней
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleRenew(c, 90);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <CalendarPlus className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Продлить +90 дней
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleRenew(c, 365);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <CalendarPlus className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Продлить +365 дней
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleResetTraffic(c);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <RefreshCw className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              {openMenu.client.status === "quota_exceeded"
                ? "Сбросить трафик и разблокировать"
                : "Сбросить счётчик трафика"}
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleCycleTrafficLimit(c);
              }}
              className="flex w-full items-center justify-between gap-2 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <span className="flex items-center gap-2.5">
                <Gauge className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                Лимит трафика
              </span>
              <span className="font-mono text-xs text-[var(--text-muted)]">
                {openMenu.client.traffic_limit_bytes > 0
                  ? `${Math.round(openMenu.client.traffic_limit_bytes / (1024 ** 3))} ГБ`
                  : "∞"}
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                setUnlimitedTarget(c);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <InfinityIcon className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Сделать бессрочным
            </button>

            <div className="my-1 border-t border-[var(--border)]" />

            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleCycleDevices(c);
              }}
              className="flex w-full items-center justify-between gap-2 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <span className="flex items-center gap-2.5">
                <Smartphone className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                Лимит устройств в подписке
              </span>
              <span className="font-mono text-xs text-[var(--text-muted)]">
                {(openMenu.client.max_devices ?? 0) > 0
                  ? `≤${openMenu.client.max_devices}`
                  : "∞"}
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleToggleWarp(c);
              }}
              className="flex w-full items-center justify-between gap-2 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <span className="flex items-center gap-2.5">
                <Shield className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                Cloudflare WARP
              </span>
              <span className="font-mono text-xs text-[var(--text-muted)]">
                {openMenu.client.use_warp ? "ON" : "OFF"}
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                openProtocolEditor(c);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Протоколы и серверы
            </button>

            <div className="my-1 border-t border-[var(--border)]" />

            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                void handleToggleEnabled(c);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--text)] hover:bg-[var(--surface-hover)]"
            >
              <Power className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              {openMenu.client.enabled ? "Отключить доступ" : "Включить доступ"}
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const c = openMenu.client;
                setOpenMenu(null);
                setDeleteTarget(c);
              }}
              className="flex w-full items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-[13px] text-[var(--err)] hover:bg-[var(--err-soft)]"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Удалить клиента
            </button>
          </div>,
          document.body
        )}

      {/* Slide-over: создание клиента */}
      <Drawer
        open={createDrawerOpen}
        onClose={() => setCreateDrawerOpen(false)}
        title="Новый клиент"
        description="Создаёт доступ, синхронизирует подключённые VPS и формирует подписку."
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setCreateDrawerOpen(false)}
            >
              Отмена
            </Button>
            <Button
              variant="primary"
              disabled={creating || !name.trim()}
              onClick={() => void handleCreate()}
            >
              <UserPlus className="h-4 w-4" />
              {creating ? "Создаю..." : "Создать клиента"}
            </Button>
          </>
        }
      >
        <form onSubmit={handleCreate} className="space-y-4">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Имя клиента *
            </label>
            <input
              required
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="igor-keenetic"
              className={INPUT_CLASS}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
                Telegram ID
              </label>
              <input
                value={tgId}
                onChange={(e) => setTgId(e.target.value)}
                placeholder="опционально"
                className={`${INPUT_CLASS} font-mono`}
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]" htmlFor="client-max-devices">
                Устройств в подписке (0 = не задан)
              </label>
              <input
                id="client-max-devices"
                type="number"
                min="0"
                max="50"
                value={maxDevices}
                onChange={(e) => setMaxDevices(e.target.value)}
                className={`${INPUT_CLASS} font-mono-tabular`}
              />
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                Клиент получает заголовок hwid-limit. Сервер число устройств не проверяет.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
                Срок (дней, 0 = ∞)
              </label>
              <input
                type="number"
                min="0"
                value={durationDays}
                onChange={(e) => setDurationDays(e.target.value)}
                className={`${INPUT_CLASS} font-mono-tabular`}
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]" htmlFor="client-traffic-limit">
                Лимит трафика, ГБ (0 = без лимита)
              </label>
              <input
                id="client-traffic-limit"
                type="number"
                min="0"
                value={limitGb}
                onChange={(e) => setLimitGb(e.target.value)}
                className={`${INPUT_CLASS} font-mono-tabular`}
              />
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                Каждый узел сравнивает лимит со своим трафиком. Общую сумму панель применяет, пока узлы на связи.
              </p>
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Заметка об оплате / устройстве
            </label>
            <input
              value={paymentNote}
              onChange={(e) => setPaymentNote(e.target.value)}
              placeholder="Например: СБП 08.12, роутер Keenetic"
              className={INPUT_CLASS}
            />
          </div>

          <div className="space-y-3 border-t border-[var(--border)] pt-4">
            <label className="flex cursor-pointer items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-elevated)] px-3.5 py-2.5 text-sm text-[var(--text)]">
              <span className="flex items-center gap-2">
                <Layers className="h-4 w-4 text-[var(--accent)]" />
                Мультиподписка (по серверам)
              </span>
              <input
                type="checkbox"
                checked={createMultiServer}
                onChange={(e) => {
                  const checked = e.target.checked;
                  setCreateMultiServer(checked);
                  if (checked && Object.keys(createServerMatrix).length === 0) {
                    setCreateServerMatrix(
                      buildDefaultServerMatrix(allServers, createProtocols)
                    );
                  }
                }}
                className="h-4 w-4 accent-[var(--accent)]"
              />
            </label>

            {!(createMultiServer && allServers.length > 0) ? (
              <div>
                <div className="mb-2 text-xs font-medium text-[var(--text-secondary)]">
                  Протоколы (1 VPS)
                </div>
                <div className="flex flex-wrap gap-2">
                  {PROTOCOL_OPTIONS.map((proto) => {
                    const active = createProtocols.includes(proto.id);
                    return (
                      <button
                        key={proto.id}
                        type="button"
                        onClick={() =>
                          setCreateProtocols(
                            toggleProtocolInList(createProtocols, proto.id)
                          )
                        }
                        className={`rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium transition-colors ${
                          active
                            ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "border-[var(--border-strong)] bg-[var(--bg)] text-[var(--text-muted)] hover:text-[var(--text)]"
                        }`}
                      >
                        {proto.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : (
              <div className="overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] p-3">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
                      <th className="py-1.5 pr-3 font-medium">Сервер</th>
                      {PROTOCOL_OPTIONS.map((p) => (
                        <th key={p.id} className="px-2 py-1.5 text-center font-medium">
                          {p.short}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)]">
                    {allServers.map((srv) => {
                      const rowProtos = createServerMatrix[srv.id] ?? [
                        ...createProtocols,
                      ];
                      const rowEnabled = rowProtos.length > 0;
                      return (
                        <tr key={srv.id}>
                          <td className="py-2 pr-3">
                            <label className="inline-flex cursor-pointer items-center gap-2 font-medium text-[var(--text)]">
                              <input
                                type="checkbox"
                                checked={rowEnabled}
                                onChange={(e) =>
                                  setCreateServerMatrix((prev) => ({
                                    ...prev,
                                    [srv.id]: e.target.checked
                                      ? createProtocols.length > 0
                                        ? [...createProtocols]
                                        : [...DEFAULT_PROTOCOLS]
                                      : [],
                                  }))
                                }
                                className="h-3.5 w-3.5 accent-[var(--accent)]"
                              />
                              <span>{srv.name}</span>
                            </label>
                          </td>
                          {PROTOCOL_OPTIONS.map((p) => (
                            <td key={p.id} className="px-2 py-2 text-center">
                              <input
                                type="checkbox"
                                checked={rowProtos.includes(p.id)}
                                onChange={() =>
                                  setCreateServerMatrix((prev) => ({
                                    ...prev,
                                    [srv.id]: toggleProtocolInList(
                                      prev[srv.id] ?? [...createProtocols],
                                      p.id
                                    ),
                                  }))
                                }
                                aria-label={`${srv.name}: ${p.label}`}
                                className="h-3.5 w-3.5 cursor-pointer accent-[var(--accent)]"
                              />
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                    {cascades.length > 0 && (
                      <tr className="bg-[var(--surface-elevated)]/45">
                        <td
                          colSpan={PROTOCOL_OPTIONS.length + 1}
                          className="px-1 py-1.5 text-[11px] font-medium text-sky-600 dark:text-sky-300"
                        >
                          Каскадные маршруты (вход через Сервер 1 · XHTTP)
                        </td>
                      </tr>
                    )}
                    {cascades.map((cItem) => {
                      const cKey = cascadeMatrixKey(cItem.id);
                      const defaultProtos: ClientProtocol[] =
                        createProtocols.includes("vless_xhttp")
                          ? ["vless_xhttp"]
                          : [];
                      const rowProtos =
                        createServerMatrix[cKey] ?? defaultProtos;
                      const rowEnabled = rowProtos.includes("vless_xhttp");
                      const cLabel =
                        cItem.subscription_label.trim() ||
                        `${cItem.exit_server_name} · Каскад`;
                      return (
                        <tr key={cKey}>
                          <td className="py-2 pr-3">
                            <label className="inline-flex cursor-pointer items-center gap-2 font-medium text-[var(--text)]">
                              <input
                                type="checkbox"
                                checked={rowEnabled}
                                onChange={(e) =>
                                  setCreateServerMatrix((prev) => ({
                                    ...prev,
                                    [cKey]: e.target.checked
                                      ? ["vless_xhttp"]
                                      : [],
                                  }))
                                }
                                className="h-3.5 w-3.5 accent-sky-500"
                              />
                              <span className="rounded bg-sky-500/18 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-600 dark:text-sky-300">
                                Каскад
                              </span>
                              <span>{cLabel}</span>
                              <span className="font-mono text-[10px] text-[var(--text-muted)]">
                                ({cItem.entry_server_name} → {cItem.exit_server_name})
                              </span>
                            </label>
                          </td>
                          {PROTOCOL_OPTIONS.map((p) => (
                            <td key={p.id} className="px-2 py-2 text-center">
                              {p.id === "vless_xhttp" ? (
                                <input
                                  type="checkbox"
                                  checked={rowEnabled}
                                  onChange={(e) =>
                                    setCreateServerMatrix((prev) => ({
                                      ...prev,
                                      [cKey]: e.target.checked
                                        ? ["vless_xhttp"]
                                        : [],
                                    }))
                                  }
                                  aria-label={`${cLabel}: ${p.label}`}
                                  className="h-3.5 w-3.5 cursor-pointer accent-sky-500"
                                />
                              ) : (
                                <span className="text-[11px] text-[var(--text-muted)] opacity-50">
                                  —
                                </span>
                              )}
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </form>
      </Drawer>

      {/* Slide-over: протоколы и мультиподписка */}
      <Drawer
        open={Boolean(editingProtoClient)}
        onClose={() => setEditingProtoClient(null)}
        title={`Протоколы · ${editingProtoClient?.name ?? ""}`}
        description="Выберите базовые протоколы и (при мультиподписке) какие протоколы выдавать на каждом VPS."
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setEditingProtoClient(null)}
            >
              Отмена
            </Button>
            <Button
              variant="primary"
              disabled={savingProtos}
              onClick={() => void handleSaveClientProtocols()}
            >
              {savingProtos ? "Сохраняю..." : "Сохранить и обновить подписку"}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <label className="flex cursor-pointer items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-elevated)] px-3.5 py-2.5 text-sm text-[var(--text)]">
            <span className="flex items-center gap-2">
              <Layers className="h-4 w-4 text-[var(--accent)]" />
              Мультиподписка (по серверам)
            </span>
            <input
              type="checkbox"
              checked={editMultiServer}
              onChange={(e) => setEditMultiServer(e.target.checked)}
              className="h-4 w-4 accent-[var(--accent)]"
            />
          </label>

          {!(editMultiServer && allServers.length > 0) ? (
            <div>
              <div className="mb-2 text-xs font-medium text-[var(--text-secondary)]">
                Протоколы клиента (1 VPS)
              </div>
              <div className="flex flex-wrap gap-2">
                {PROTOCOL_OPTIONS.map((proto) => {
                  const active = editProtocols.includes(proto.id);
                  return (
                    <button
                      key={proto.id}
                      type="button"
                      onClick={() =>
                        setEditProtocols(
                          toggleProtocolInList(editProtocols, proto.id)
                        )
                      }
                      className={`rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium transition-colors ${
                        active
                          ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border-strong)] bg-[var(--bg)] text-[var(--text-muted)] hover:text-[var(--text)]"
                      }`}
                    >
                      {proto.label}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] p-3">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border)] text-[var(--text-muted)]">
                    <th className="py-1.5 pr-3 font-medium">Сервер</th>
                    {PROTOCOL_OPTIONS.map((p) => (
                      <th key={p.id} className="px-2 py-1.5 text-center font-medium">
                        {p.short}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border)]">
                  {allServers.map((srv) => {
                    const rowProtos = editServerMatrix[srv.id] ?? [];
                    const rowEnabled = rowProtos.length > 0;
                    return (
                      <tr key={srv.id}>
                        <td className="py-2 pr-3">
                          <label className="inline-flex cursor-pointer items-center gap-2 font-medium text-[var(--text)]">
                            <input
                              type="checkbox"
                              checked={rowEnabled}
                              onChange={(e) =>
                                setEditServerMatrix((prev) => ({
                                  ...prev,
                                  [srv.id]: e.target.checked
                                    ? editProtocols.length > 0
                                      ? [...editProtocols]
                                      : [...DEFAULT_PROTOCOLS]
                                    : [],
                                }))
                              }
                              className="h-3.5 w-3.5 accent-[var(--accent)]"
                            />
                            <span>{srv.name}</span>
                          </label>
                        </td>
                        {PROTOCOL_OPTIONS.map((p) => (
                          <td key={p.id} className="px-2 py-2 text-center">
                            <input
                              type="checkbox"
                              checked={rowProtos.includes(p.id)}
                              onChange={() =>
                                setEditServerMatrix((prev) => ({
                                  ...prev,
                                  [srv.id]: toggleProtocolInList(
                                    prev[srv.id] ?? [],
                                    p.id
                                  ),
                                }))
                              }
                              aria-label={`${srv.name}: ${p.label}`}
                              className="h-3.5 w-3.5 cursor-pointer accent-[var(--accent)]"
                            />
                          </td>
                        ))}
                      </tr>
                    );
                  })}
                  {cascades.length > 0 && (
                    <tr className="bg-[var(--surface-elevated)]/45">
                      <td
                        colSpan={PROTOCOL_OPTIONS.length + 1}
                        className="px-1 py-1.5 text-[11px] font-medium text-sky-600 dark:text-sky-300"
                      >
                        Каскадные маршруты (вход через Сервер 1 · XHTTP)
                      </td>
                    </tr>
                  )}
                  {cascades.map((cItem) => {
                    const cKey = cascadeMatrixKey(cItem.id);
                    const rowProtos = editServerMatrix[cKey] ?? [];
                    const rowEnabled = rowProtos.includes("vless_xhttp");
                    const cLabel =
                      cItem.subscription_label.trim() ||
                      `${cItem.exit_server_name} · Каскад`;
                    return (
                      <tr key={cKey}>
                        <td className="py-2 pr-3">
                          <label className="inline-flex cursor-pointer items-center gap-2 font-medium text-[var(--text)]">
                            <input
                              type="checkbox"
                              checked={rowEnabled}
                              onChange={(e) =>
                                setEditServerMatrix((prev) => ({
                                  ...prev,
                                  [cKey]: e.target.checked
                                    ? ["vless_xhttp"]
                                    : [],
                                }))
                              }
                              className="h-3.5 w-3.5 accent-sky-500"
                            />
                            <span className="rounded bg-sky-500/18 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-600 dark:text-sky-300">
                              Каскад
                            </span>
                            <span>{cLabel}</span>
                            <span className="font-mono text-[10px] text-[var(--text-muted)]">
                              ({cItem.entry_server_name} → {cItem.exit_server_name})
                            </span>
                            {!cItem.publish_in_subscription && (
                              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-600 dark:text-amber-300">
                                выкл в общей мультиподписке
                              </span>
                            )}
                          </label>
                        </td>
                        {PROTOCOL_OPTIONS.map((p) => (
                          <td key={p.id} className="px-2 py-2 text-center">
                            {p.id === "vless_xhttp" ? (
                              <input
                                type="checkbox"
                                checked={rowEnabled}
                                onChange={(e) =>
                                  setEditServerMatrix((prev) => ({
                                    ...prev,
                                    [cKey]: e.target.checked
                                      ? ["vless_xhttp"]
                                      : [],
                                  }))
                                }
                                aria-label={`${cLabel}: ${p.label}`}
                                className="h-3.5 w-3.5 cursor-pointer accent-sky-500"
                              />
                            ) : (
                              <span className="text-[11px] text-[var(--text-muted)] opacity-50">
                                —
                              </span>
                            )}
                          </td>
                        ))}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Drawer>

      <QrModal
        bundle={activeBundle}
        clientId={activeClientId}
        serverId={server?.id ?? null}
        onClose={() => {
          setActiveBundle(null);
          setActiveClientId(null);
        }}
      />

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`Удалить клиента «${deleteTarget?.name ?? ""}»?`}
        description="Доступ клиента и его ссылка подписки будут отозваны на всех подключённых серверах. Это действие нельзя отменить."
        confirmLabel="Удалить клиента"
        danger
        busy={Boolean(deleteTarget && busyClientId === deleteTarget.id)}
        onConfirm={() => void handleConfirmDelete()}
        onCancel={() => setDeleteTarget(null)}
      />

      <ConfirmDialog
        open={Boolean(unlimitedTarget)}
        title={`Сделать доступ «${unlimitedTarget?.name ?? ""}» бессрочным?`}
        description="Ограничение по дате истечения будет снято, а клиент станет активным без срока окончания."
        confirmLabel="Сделать бессрочным"
        busy={Boolean(unlimitedTarget && busyClientId === unlimitedTarget.id)}
        onConfirm={() => {
          const target = unlimitedTarget;
          setUnlimitedTarget(null);
          if (target) void handleRenew(target, null);
        }}
        onCancel={() => setUnlimitedTarget(null)}
      />

      <ConfirmDialog
        open={confirmSyncAll}
        title="Синхронизировать всех клиентов на всех VPS?"
        description="Конфигурации и подписки будут обновлены на всех подключённых серверах. Активные VPN-сессии могут кратковременно переподключиться."
        confirmLabel="Синхронизировать"
        busy={syncingAll}
        onConfirm={() => {
          setConfirmSyncAll(false);
          void handleSyncAll();
        }}
        onCancel={() => setConfirmSyncAll(false)}
      />

      {bulkAccessModal && (
        <div
          role="dialog"
          aria-modal="true"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget && !savingMultiSelection) {
              setBulkAccessModal(null);
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
        >
          <div className="flex max-h-[88vh] w-full max-w-lg flex-col rounded-2xl border border-[var(--border)] bg-[var(--surface)] shadow-2xl">
            <div className="flex items-start justify-between gap-3 border-b border-[var(--border)] px-5 py-4">
              <div>
                <h3 className="text-sm font-semibold text-[var(--text)]">
                  {bulkAccessModal.action === "enable" ? "Включить" : "Исключить"}{" "}
                  «{bulkAccessModal.targetLabel}» в мультиподписке
                </h3>
                {bulkAccessModal.targetSubtitle && (
                  <p className="mt-0.5 font-mono text-xs text-[var(--text-muted)]">
                    {bulkAccessModal.targetSubtitle}
                  </p>
                )}
              </div>
              <button
                type="button"
                disabled={savingMultiSelection}
                onClick={() => setBulkAccessModal(null)}
                aria-label="Закрыть"
                className="rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--surface-hover)]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-4 overflow-y-auto px-5 py-4">
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setBulkScope("all")}
                  className={`rounded-xl border px-3 py-2.5 text-left text-xs transition ${
                    bulkScope === "all"
                      ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
                      : "border-[var(--border)] bg-[var(--bg)] text-[var(--text-muted)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="font-semibold">
                    Для всех ({clients.length})
                  </div>
                  <div className="mt-0.5 text-[11px] opacity-80">
                    {bulkAccessModal.action === "enable"
                      ? "Выдать всем пользователям"
                      : "Убрать у всех пользователей"}
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => setBulkScope("selected")}
                  className={`rounded-xl border px-3 py-2.5 text-left text-xs transition ${
                    bulkScope === "selected"
                      ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
                      : "border-[var(--border)] bg-[var(--bg)] text-[var(--text-muted)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="font-semibold">Выборочно</div>
                  <div className="mt-0.5 text-[11px] opacity-80">
                    Отметить галочками кому{" "}
                    {bulkAccessModal.action === "enable"
                      ? "включить"
                      : "выключить"}
                  </div>
                </button>
              </div>

              {bulkScope === "selected" && (
                <div className="space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="relative flex-1">
                      <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
                      <input
                        value={bulkSearch}
                        onChange={(e) => setBulkSearch(e.target.value)}
                        placeholder="Поиск пользователя..."
                        className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg)] pr-2.5 pl-8 text-xs text-[var(--text)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent)] focus:outline-none"
                      />
                    </div>
                    <div className="flex items-center gap-1.5 text-[11px]">
                      <button
                        type="button"
                        onClick={() =>
                          setBulkSelectedIds(clients.map((c) => c.id))
                        }
                        className="rounded border border-[var(--border)] px-2 py-1 text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
                      >
                        Все
                      </button>
                      <button
                        type="button"
                        onClick={() => setBulkSelectedIds([])}
                        className="rounded border border-[var(--border)] px-2 py-1 text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
                      >
                        Снять
                      </button>
                      <span className="font-mono text-[var(--text-muted)]">
                        {bulkSelectedIds.length}/{clients.length}
                      </span>
                    </div>
                  </div>

                  <div className="max-h-64 divide-y divide-[var(--border)] overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--bg)]">
                    {clients
                      .filter((c) => {
                        const q = bulkSearch.trim().toLowerCase();
                        if (!q) return true;
                        return (
                          c.name.toLowerCase().includes(q) ||
                          (c.tg_id ?? "").toLowerCase().includes(q)
                        );
                      })
                      .map((c) => {
                        const checked = bulkSelectedIds.includes(c.id);
                        const hasNow = clientHasTargetEnabled(
                          c,
                          bulkAccessModal.targetType,
                          bulkAccessModal.targetId
                        );
                        return (
                          <label
                            key={c.id}
                            className="flex cursor-pointer items-center justify-between gap-3 px-3 py-2 text-xs hover:bg-[var(--surface-hover)]/50"
                          >
                            <span className="flex min-w-0 items-center gap-2.5">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() =>
                                  setBulkSelectedIds((prev) =>
                                    prev.includes(c.id)
                                      ? prev.filter((id) => id !== c.id)
                                      : [...prev, c.id]
                                  )
                                }
                                className="h-3.5 w-3.5 accent-[var(--accent)]"
                              />
                              <span className="truncate font-medium text-[var(--text)]">
                                {c.name}
                              </span>
                              {c.tg_id && (
                                <span className="font-mono text-[11px] text-[var(--text-muted)]">
                                  tg:{c.tg_id}
                                </span>
                              )}
                            </span>
                            <span
                              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                hasNow
                                  ? "bg-emerald-500/12 text-emerald-600 dark:text-emerald-400"
                                  : "bg-zinc-500/15 text-[var(--text-muted)]"
                              }`}
                            >
                              {hasNow ? "сейчас вкл" : "сейчас выкл"}
                            </span>
                          </label>
                        );
                      })}
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] px-5 py-3.5">
              <Button
                variant="secondary"
                disabled={savingMultiSelection}
                onClick={() => setBulkAccessModal(null)}
              >
                Отмена
              </Button>
              <Button
                variant="primary"
                disabled={
                  savingMultiSelection ||
                  (bulkScope === "selected" && bulkSelectedIds.length === 0)
                }
                onClick={() => void handleApplyBulkAccess()}
              >
                {savingMultiSelection ? (
                  <>
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    Применяю...
                  </>
                ) : bulkAccessModal.action === "enable" ? (
                  "Включить и применить"
                ) : (
                  "Исключить и применить"
                )}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
