import {
  ArrowLeftRight,
  ArrowRight,
  Check,
  Code2,
  Copy,
  Edit3,
  GitBranch,
  Globe,
  Plus,
  PowerOff,
  RefreshCw,
  Rocket,
  Server,
  Shield,
  ShieldAlert,
  Smartphone,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { ConfirmDialog } from "../components/ui";
import type {
  CascadeItem,
  CascadeRoutingMode,
  CascadeTransport,
  RoutingCategory,
  ServerItem,
} from "../types";

interface CascadePageProps {
  servers: ServerItem[];
  onOpenAddServer: () => void;
}

const ROUTING_MODE_LABELS: Record<
  CascadeRoutingMode,
  { title: string; subtitle: string }
> = {
  all_except_ru: {
    title: "Всё зарубежное через Сервер 2, РФ напрямую",
    subtitle:
      "Оптимально для связки РФ-мост → Зарубежный VPS: .ru / банки / госуслуги идут напрямую с Сервера 1.",
  },
  only_selected_via_cascade: {
    title: "Только выбранные сервисы и домены через Сервер 2",
    subtitle:
      "Точечный каскад: YouTube, Instagram, AI и указанные домены уходят в Сервер 2, остальное напрямую.",
  },
  all_via_cascade: {
    title: "Весь трафик целиком через Сервер 2",
    subtitle:
      "Максимальная изоляция: весь входящий трафик Сервера 1 заворачивается в выходной сервер.",
  },
};

const DEFAULT_CATEGORIES = ["ru-blocked", "youtube", "meta", "discord", "ai"];

function parseDomainList(raw: string): string[] {
  return raw
    .split(/[\n,;]+/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
}

function tunnelLabel(state: string | undefined): string {
  if (state === "connected") return "туннель открыт";
  if (state === "connecting") return "туннель подключается";
  if (state === "error") return "ошибка туннеля";
  return "туннель закрыт";
}

function serverOptionLabel(srv: ServerItem): string {
  const host = srv.domain || srv.host || srv.ssh_alias;
  return `${srv.name} (${host}) — ${tunnelLabel(srv.tunnel?.state)}`;
}

function serverSubtitle(srv: ServerItem | undefined): string {
  if (!srv) return "не выбран";
  const host = srv.domain || srv.host || `ssh ${srv.ssh_alias}`;
  return `${host} · ${tunnelLabel(srv.tunnel?.state)}`;
}

export function CascadePage({ servers, onOpenAddServer }: CascadePageProps) {
  const [cascades, setCascades] = useState<CascadeItem[]>([]);
  const [categories, setCategories] = useState<RoutingCategory[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Form state (create or edit)
  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [entryServerId, setEntryServerId] = useState("");
  const [exitServerId, setExitServerId] = useState("");
  const [backupExitServerId, setBackupExitServerId] = useState("");
  const [transport, setTransport] = useState<CascadeTransport>("vless_reality");
  const [mtu, setMtu] = useState(1280);
  const [failoverEnabled, setFailoverEnabled] = useState(true);
  const [failoverTimeoutSec, setFailoverTimeoutSec] = useState(15);
  const [routingMode, setRoutingMode] =
    useState<CascadeRoutingMode>("all_except_ru");
  const [selectedCategories, setSelectedCategories] =
    useState<string[]>(DEFAULT_CATEGORIES);
  const [customCascadeRaw, setCustomCascadeRaw] = useState("");
  const [customDirectRaw, setCustomDirectRaw] = useState("");
  const [serviceRoutes, setServiceRoutes] = useState<Record<string, string>>({});
  const [publishInSubscription, setPublishInSubscription] = useState(true);
  const [subscriptionLabel, setSubscriptionLabel] = useState("");
  const [entryFailoverEnabled, setEntryFailoverEnabled] = useState(true);
  const [deployBusyId, setDeployBusyId] = useState<string | null>(null);

  // Preview modal state
  const [previewTitle, setPreviewTitle] = useState<string | null>(null);
  const [previewJson, setPreviewJson] = useState<string>("");
  const [copiedPreview, setCopiedPreview] = useState(false);
  const [confirmAction, setConfirmAction] = useState<{
    title: string;
    description: string;
    confirmLabel: string;
    danger?: boolean;
    run: () => Promise<void>;
  } | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [list, cats] = await Promise.all([
        api.listCascades(),
        api.routingCategories(),
      ]);
      setCascades(list);
      setCategories(cats);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка загрузки каскадов");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (editingId) return;
    const connected = servers.filter((srv) => srv.tunnel?.state === "connected");
    if (!entryServerId && connected[0]) {
      setEntryServerId(connected[0].id);
    }
    if (!exitServerId) {
      const entryId = entryServerId || connected[0]?.id;
      const exit = connected.find((srv) => srv.id !== entryId);
      if (exit) setExitServerId(exit.id);
    }
  }, [servers, entryServerId, exitServerId, editingId]);

  const entryServer = useMemo(
    () => servers.find((s) => s.id === entryServerId),
    [servers, entryServerId]
  );
  const exitServer = useMemo(
    () => servers.find((s) => s.id === exitServerId),
    [servers, exitServerId]
  );
  const backupServer = useMemo(
    () => servers.find((s) => s.id === backupExitServerId),
    [servers, backupExitServerId]
  );

  const vpnCategories = useMemo(
    () => categories.filter((c) => c.direction_hint === "vpn"),
    [categories]
  );

  const handleEntryChange = (newEntryId: string) => {
    setEntryServerId(newEntryId);
    if (newEntryId === exitServerId) {
      const alt = servers.find((s) => s.id !== newEntryId);
      setExitServerId(alt?.id ?? "");
    }
    if (newEntryId === backupExitServerId) {
      setBackupExitServerId("");
    }
  };

  const handleExitChange = (newExitId: string) => {
    setExitServerId(newExitId);
    if (newExitId === backupExitServerId) {
      setBackupExitServerId("");
    }
  };

  const handleSwapServers = () => {
    if (!entryServerId || !exitServerId) return;
    const prevEntry = entryServerId;
    setEntryServerId(exitServerId);
    setExitServerId(prevEntry);
  };

  const toggleCategory = (id: string) => {
    setSelectedCategories((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const resetForm = () => {
    setEditingId(null);
    setName("");
    setEntryServerId(servers[0]?.id ?? "");
    setExitServerId(servers[1]?.id ?? "");
    setBackupExitServerId("");
    setTransport("vless_reality");
    setMtu(1280);
    setFailoverEnabled(true);
    setFailoverTimeoutSec(15);
    setRoutingMode("all_except_ru");
    setSelectedCategories(DEFAULT_CATEGORIES);
    setCustomCascadeRaw("");
    setCustomDirectRaw("");
    setServiceRoutes({});
    setPublishInSubscription(true);
    setSubscriptionLabel("");
    setEntryFailoverEnabled(true);
  };

  const startEdit = (item: CascadeItem) => {
    setEditingId(item.id);
    setName(item.name);
    setEntryServerId(item.entry_server_id);
    setExitServerId(item.exit_server_id);
    setBackupExitServerId(item.backup_exit_server_id ?? "");
    setTransport(item.transport);
    setMtu(item.mtu);
    setFailoverEnabled(item.failover_enabled);
    setFailoverTimeoutSec(item.failover_timeout_sec);
    setRoutingMode(item.routing_mode);
    setSelectedCategories(item.routing_categories);
    setCustomCascadeRaw(item.custom_cascade_domains.join("\n"));
    setCustomDirectRaw(item.custom_direct_domains.join("\n"));
    setServiceRoutes(item.service_routes ?? {});
    setPublishInSubscription(Boolean(item.publish_in_subscription));
    setSubscriptionLabel(item.subscription_label ?? "");
    setEntryFailoverEnabled(item.entry_failover_enabled ?? true);
    setNotice(null);
    setError(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);

    if (!entryServerId || !exitServerId) {
      setError("Выберите оба сервера: Сервер 1 (входной) и Сервер 2 (выходной).");
      return;
    }
    if (entryServerId === exitServerId) {
      setError("Сервер 1 (входной) и Сервер 2 (выходной) должны быть разными серверами.");
      return;
    }

    const computedName =
      name.trim() ||
      `${entryServer?.name ?? "Сервер 1"} → ${exitServer?.name ?? "Сервер 2"}`;

    const payload = {
      name: computedName,
      entry_server_id: entryServerId,
      exit_server_id: exitServerId,
      backup_exit_server_id: backupExitServerId || "",
      transport,
      mtu: Number(mtu) || 1280,
      failover_enabled: failoverEnabled,
      failover_timeout_sec: Number(failoverTimeoutSec) || 15,
      routing_mode: routingMode,
      routing_categories: selectedCategories,
      custom_cascade_domains: parseDomainList(customCascadeRaw),
      custom_direct_domains: parseDomainList(customDirectRaw),
      service_routes: Object.fromEntries(
        Object.entries(serviceRoutes).filter(
          ([, srvId]) => srvId && srvId !== entryServerId
        )
      ),
      publish_in_subscription: publishInSubscription,
      subscription_label: subscriptionLabel.trim(),
      entry_failover_enabled: entryFailoverEnabled,
      enabled: true,
    };

    setSaving(true);
    try {
      if (editingId) {
        await api.updateCascade(editingId, payload);
        setNotice(`Цепочка «${computedName}» обновлена.`);
      } else {
        await api.createCascade({
          ...payload,
          backup_exit_server_id: backupExitServerId || null,
        });
        setNotice(
          `Цепочка «${computedName}» сохранена. Можно открыть превью Xray-конфига для Сервера 1.`
        );
      }
      resetForm();
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить цепочку");
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async (item: CascadeItem) => {
    try {
      await api.updateCascade(item.id, { enabled: !item.enabled });
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка переключения цепочки");
    }
  };

  const handleDelete = async (item: CascadeItem) => {
    setError(null);
    setNotice(null);
    try {
      const res = await api.deleteCascade(item.id);
      if (editingId === item.id) resetForm();
      await loadData();
      if (res.warnings.length > 0) {
        setError(`Каскад «${item.name}» удалён, но: ${res.warnings.join("; ")}`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка удаления цепочки");
    }
  };

  const handlePreview = async (item: CascadeItem) => {
    setError(null);
    try {
      const res = await api.previewCascade(item.id);
      setPreviewTitle(`${item.name} — конфиг Xray для Сервера 1 (${item.entry_server_name})`);
      setPreviewJson(res.entry_xray_config_json);
      setCopiedPreview(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось собрать превью конфига");
    }
  };

  const handleApplyLive = async (item: CascadeItem) => {
    setDeployBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const res = await api.applyCascadeLive(item.id);
      setNotice(res.message);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось применить каскад на VPS");
    } finally {
      setDeployBusyId(null);
    }
  };

  const handleClearLive = async (item: CascadeItem) => {
    setDeployBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const res = await api.clearCascadeLive(item.id);
      await loadData();
      if (res.warnings.length > 0) {
        setError(`${res.message} Но: ${res.warnings.join("; ")}`);
      } else {
        setNotice(res.message);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось отключить каскад на VPS");
    } finally {
      setDeployBusyId(null);
    }
  };

  const handleToggleEntryFailover = async (item: CascadeItem, active: boolean) => {
    setDeployBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const res = await api.toggleCascadeFailover(item.id, active);
      setNotice(res.message);
      await loadData();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Не удалось переключить режим резерва каскада"
      );
    } finally {
      setDeployBusyId(null);
    }
  };

  const copyPreview = async () => {
    try {
      await navigator.clipboard.writeText(previewJson);
      setCopiedPreview(true);
      setTimeout(() => setCopiedPreview(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  const canCreate = servers.length >= 2 && Boolean(entryServerId) && Boolean(exitServerId) && entryServerId !== exitServerId;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
              Каскад (Цепочки серверов)
            </h1>
            <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
              До 3 VPS · Живое применение
            </span>
          </div>
          <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
            Ручная сборка маршрута: <strong>Сервер 1 (входной / мост)</strong> →{" "}
            <strong>Сервер 2 (выходной)</strong> + опциональный резервный выход с
            auto-failover и правилами маршрутизации.
          </p>
        </div>

        <button
          type="button"
          onClick={onOpenAddServer}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs font-medium text-zinc-800 transition hover:bg-zinc-100 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          <Plus className="h-3.5 w-3.5" />
          Добавить VPS в панель
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-700 dark:text-rose-300">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-xs text-emerald-700 dark:text-emerald-300">
          {notice}
        </div>
      )}

      {/* Visual Chain Builder */}
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-5 rounded-2xl border border-zinc-200 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-[var(--accent)]" />
            <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              {editingId ? "Редактирование цепочки" : "Конструктор цепочки"}
            </h2>
          </div>
          {editingId && (
            <button
              type="button"
              onClick={resetForm}
              className="text-xs text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
            >
              Отменить редактирование
            </button>
          )}
        </div>

        {servers.length < 2 && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-200">
            <div>
              <strong>
                {servers.length === 0
                  ? "Серверов пока нет."
                  : "Добавлен один сервер."}
              </strong>{" "}
              Для каскада «Сервер 1 → Сервер 2» нужен второй VPS.
            </div>
            <button
              type="button"
              onClick={onOpenAddServer}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-amber-500"
            >
              <Plus className="h-3.5 w-3.5" />
              {servers.length === 0 ? "Добавить VPS" : "Добавить второй VPS"}
            </button>
          </div>
        )}

        {/* Visual Node Picker: Server 1 -> Server 2 -> Backup */}
        <div className="space-y-2.5">
          <div className="flex items-center gap-2 text-[11px] text-zinc-500 dark:text-zinc-400">
            <Smartphone className="h-3.5 w-3.5 shrink-0" />
            <span>
              Маршрут трафика: <strong>Устройства (Happ / Hiddify / Keenetic)</strong> →
              Сервер 1 (вход) → Сервер 2 (выход) → Интернет
            </span>
          </div>

          <div className="grid grid-cols-1 items-stretch gap-3 lg:grid-cols-[1fr_auto_1fr_auto_1fr]">
            {/* Node 1: Entry Server */}
            <div className="flex flex-col justify-between rounded-xl border border-sky-500/30 bg-sky-500/5 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-sky-700 dark:text-sky-300">
                  <Server className="h-3.5 w-3.5 shrink-0" />
                  Сервер 1 · Входной
                </span>
                <span className="shrink-0 rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:text-sky-300">
                  Entry / Мост
                </span>
              </div>
              <select
                value={entryServerId}
                onChange={(e) => handleEntryChange(e.target.value)}
                className="mt-3 w-full rounded-lg border border-zinc-200 bg-white px-2.5 py-2 text-xs font-medium text-zinc-900 focus:border-sky-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              >
                <option value="">— Выберите входной сервер —</option>
                {servers.map((srv) => (
                  <option key={srv.id} value={srv.id}>
                    {serverOptionLabel(srv)}
                  </option>
                ))}
              </select>
              <div className="mt-2 truncate font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                {serverSubtitle(entryServer)}
              </div>
            </div>

            {/* Swap button between Server 1 and Server 2 */}
            <div className="flex items-center justify-center">
              <button
                type="button"
                onClick={handleSwapServers}
                disabled={!entryServerId || !exitServerId}
                title="Поменять Сервер 1 и Сервер 2 местами"
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-zinc-50 p-2 text-zinc-600 transition hover:bg-zinc-200/70 disabled:opacity-40 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                <ArrowLeftRight className="h-3.5 w-3.5" />
              </button>
            </div>

            {/* Node 2: Exit Server */}
            <div className="flex flex-col justify-between rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
                  <Globe className="h-3.5 w-3.5 shrink-0" />
                  Сервер 2 · Выходной
                </span>
                <span className="shrink-0 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                  Exit
                </span>
              </div>
              <select
                value={exitServerId}
                onChange={(e) => handleExitChange(e.target.value)}
                className="mt-3 w-full rounded-lg border border-zinc-200 bg-white px-2.5 py-2 text-xs font-medium text-zinc-900 focus:border-emerald-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              >
                <option value="">— Выберите выходной сервер —</option>
                {servers
                  .filter((srv) => srv.id !== entryServerId)
                  .map((srv) => (
                    <option key={srv.id} value={srv.id}>
                      {serverOptionLabel(srv)}
                    </option>
                  ))}
              </select>
              {exitServer && exitServer.tunnel?.state !== "connected" && (
                <p className="mt-2 text-[11px] text-amber-700 dark:text-amber-300">
                  Туннель «{exitServer.name}» закрыт. Запись каскада останется локальной, пока нет связи с этим узлом.
                </p>
              )}
              <div className="mt-2 truncate font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                {serverSubtitle(exitServer)}
              </div>
            </div>

            <div className="hidden items-center justify-center text-zinc-400 lg:flex">
              <ArrowRight className="h-4 w-4 opacity-50" />
            </div>

            {/* Node 3: Optional Backup Exit */}
            <div className="flex flex-col justify-between rounded-xl border border-dashed border-zinc-300 bg-zinc-50/70 p-4 dark:border-zinc-700 dark:bg-zinc-950/60">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                  <Shield className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                  Резервный выход
                </span>
                <span className="shrink-0 rounded bg-zinc-200 px-1.5 py-0.5 text-[10px] font-medium text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400">
                  Failover
                </span>
              </div>
              <select
                value={backupExitServerId}
                onChange={(e) => setBackupExitServerId(e.target.value)}
                className="mt-3 w-full rounded-lg border border-zinc-200 bg-white px-2.5 py-2 text-xs font-medium text-zinc-900 focus:border-amber-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              >
                <option value="">Без резервного сервера</option>
                {servers
                  .filter((srv) => srv.id !== entryServerId && srv.id !== exitServerId)
                  .map((srv) => (
                    <option key={srv.id} value={srv.id}>
                      {serverOptionLabel(srv)}
                    </option>
                  ))}
              </select>
              <div className="mt-2 truncate font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                {backupServer ? serverSubtitle(backupServer) : "опционально (3-й VPS)"}
              </div>
            </div>
          </div>
        </div>

        {/* Link Settings */}
        <div className="grid grid-cols-1 gap-4 pt-1 md:grid-cols-2 lg:grid-cols-4">
          <div>
            <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
              Название цепочки
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={
                entryServer && exitServer
                  ? `${entryServer.name} → ${exitServer.name}`
                  : "Например: РФ Мост → Нидерланды"
              }
              className="mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs text-zinc-900 focus:border-zinc-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
              Транспорт между серверами
            </label>
            <select
              value={transport}
              onChange={(e) => setTransport(e.target.value as CascadeTransport)}
              className="mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs text-zinc-900 focus:border-zinc-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
            >
              <option value="vless_reality">VLESS REALITY (TCP Vision · 443)</option>
              <option value="amneziawg">AmneziaWG (UDP туннель)</option>
            </select>
          </div>

          <details className="rounded-lg border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800">
            <summary className="cursor-pointer font-medium text-zinc-700 dark:text-zinc-300">
              MTU канала, сейчас {mtu}
            </summary>
            <label className="mt-2 block text-xs font-medium text-zinc-700 dark:text-zinc-300" htmlFor="cascade-mtu">
              MTU
            </label>
            <input
              id="cascade-mtu"
              type="number"
              min={576}
              max={1500}
              value={mtu}
              onChange={(e) => setMtu(Number(e.target.value))}
              className="mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 font-mono text-xs text-zinc-900 focus:border-zinc-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </details>

          <div>
            <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
              Auto-Failover (проверка, сек)
            </label>
            <div className="mt-1.5 flex items-center gap-2">
              <button
                type="button"
                onClick={() => setFailoverEnabled((v) => !v)}
                className={`rounded-lg border px-2.5 py-2 text-xs font-medium transition ${
                  failoverEnabled
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                    : "border-zinc-200 bg-zinc-50 text-zinc-500 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-400"
                }`}
              >
                {failoverEnabled ? "Вкл" : "Выкл"}
              </button>
              <input
                type="number"
                min={5}
                max={120}
                disabled={!failoverEnabled}
                value={failoverTimeoutSec}
                onChange={(e) => setFailoverTimeoutSec(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 font-mono text-xs text-zinc-900 disabled:opacity-40 focus:border-zinc-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
              />
            </div>
          </div>
        </div>

        {/* Subscription publication & Entry failover */}
        <div className="space-y-3 rounded-xl border border-sky-500/25 bg-sky-500/5 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={publishInSubscription}
                onChange={(e) => setPublishInSubscription(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-zinc-300 text-sky-600 focus:ring-sky-500 dark:border-zinc-700 dark:bg-zinc-900"
              />
              <span>
                <span className="block text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                  Публиковать в подписках отдельным профилем (мульти-каскад)
                </span>
                <span className="mt-0.5 block text-[11px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                  Создаёт изолированный вход <code className="font-mono">/xh-...</code> на Сервере 1 без изменения прямых подключений. Можно держать несколько каскадов на одном входном VPS (например, RU → Finland и RU → NL).
                </span>
              </span>
            </label>
          </div>

          {publishInSubscription && (
            <div className="grid grid-cols-1 gap-3 pt-1 md:grid-cols-2">
              <div>
                <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                  Название профиля в подписке (Happ / страница подписки)
                </label>
                <input
                  type="text"
                  value={subscriptionLabel}
                  onChange={(e) => setSubscriptionLabel(e.target.value)}
                  placeholder={
                    exitServer
                      ? `${exitServer.name} · Каскад`
                      : "Например: 🇫🇮 Finland · Каскад"
                  }
                  className="mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs text-zinc-900 focus:border-sky-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
                />
              </div>

              <div className="flex items-center">
                <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-zinc-200 bg-white px-3 py-2 dark:border-zinc-800 dark:bg-zinc-950">
                  <input
                    type="checkbox"
                    checked={entryFailoverEnabled}
                    onChange={(e) => setEntryFailoverEnabled(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-zinc-300 text-amber-600 focus:ring-amber-500 dark:border-zinc-700 dark:bg-zinc-900"
                  />
                  <span>
                    <span className="block text-xs font-medium text-zinc-800 dark:text-zinc-200">
                      Авто-резерв при недоступности Сервера 1 (RU)
                    </span>
                    <span className="block text-[11px] text-zinc-500 dark:text-zinc-400">
                      Если TCP 443 на Сервере 1 не отвечает 3 проверки подряд — профиль подписки переключится напрямую на Сервер 2, а после восстановления вернётся обратно.
                    </span>
                  </span>
                </label>
              </div>
            </div>
          )}
        </div>

        {/* Routing mode on Server 1 */}
        <div className="space-y-3 border-t border-zinc-200 pt-4 dark:border-zinc-800">
          <div className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
            Правила маршрутизации на Сервере 1 (какой трафик отправлять в Сервер 2)
          </div>
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
            {(
              Object.entries(ROUTING_MODE_LABELS) as [
                CascadeRoutingMode,
                { title: string; subtitle: string },
              ][]
            ).map(([modeKey, info]) => {
              const active = routingMode === modeKey;
              return (
                <button
                  key={modeKey}
                  type="button"
                  onClick={() => setRoutingMode(modeKey)}
                  className={`rounded-xl border p-3 text-left transition ${
                    active
                      ? "border-zinc-900 bg-zinc-900/5 dark:border-zinc-200 dark:bg-zinc-100/5"
                      : "border-zinc-200 hover:border-zinc-300 dark:border-zinc-800 dark:hover:border-zinc-700"
                  }`}
                >
                  <div className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                    {info.title}
                  </div>
                  <div className="mt-1 text-[11px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                    {info.subtitle}
                  </div>
                </button>
              );
            })}
          </div>

          {routingMode === "only_selected_via_cascade" && vpnCategories.length > 0 && (
            <div className="pt-1">
              <div className="mb-2 text-xs font-medium text-zinc-600 dark:text-zinc-400">
                Группы сервисов через Сервер 2:
              </div>
              <div className="flex flex-wrap gap-2">
                {vpnCategories.map((cat) => {
                  const checked = selectedCategories.includes(cat.id);
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => toggleCategory(cat.id)}
                      className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                        checked
                          ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-zinc-200 text-zinc-600 hover:bg-zinc-100 dark:border-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800"
                      }`}
                    >
                      {cat.title}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {servers.filter((s) => s.id !== entryServerId).length >= 2 && vpnCategories.length > 0 && (
            <div className="space-y-2 rounded-xl border border-zinc-200 bg-zinc-50/70 p-3.5 dark:border-zinc-800 dark:bg-zinc-950/60">
              <div>
                <div className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                  Развести сервисы по разным выходам (опционально)
                </div>
                <p className="text-[11px] text-zinc-500 dark:text-zinc-400">
                  Например: AI (ChatGPT/Claude) направить через Финляндию, а YouTube — через Нидерланды.
                </p>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {vpnCategories.slice(0, 6).map((cat) => (
                  <div
                    key={cat.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 dark:border-zinc-800 dark:bg-zinc-900"
                  >
                    <span className="truncate text-xs text-zinc-700 dark:text-zinc-300">
                      {cat.title}
                    </span>
                    <select
                      value={serviceRoutes[cat.id] ?? ""}
                      onChange={(e) =>
                        setServiceRoutes((prev) => ({
                          ...prev,
                          [cat.id]: e.target.value,
                        }))
                      }
                      className="max-w-36 rounded border border-zinc-200 bg-zinc-50 px-1.5 py-1 text-[11px] text-zinc-800 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-200"
                    >
                      <option value="">По умолчанию</option>
                      {servers
                        .filter((s) => s.id !== entryServerId)
                        .map((srv) => (
                          <option key={srv.id} value={srv.id}>
                            {srv.name}
                          </option>
                        ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 pt-1 md:grid-cols-2">
            <div>
              <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                Свои домены → через Сервер 2 (по одному в строке)
              </label>
              <textarea
                rows={2}
                value={customCascadeRaw}
                onChange={(e) => setCustomCascadeRaw(e.target.value)}
                placeholder="openai.com&#10;claude.ai"
                className="mt-1 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 font-mono text-xs text-zinc-900 focus:border-zinc-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                Свои домены → напрямую с Сервера 1 (Direct)
              </label>
              <textarea
                rows={2}
                value={customDirectRaw}
                onChange={(e) => setCustomDirectRaw(e.target.value)}
                placeholder="gosuslugi.ru&#10;sberbank.ru"
                className="mt-1 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 font-mono text-xs text-zinc-900 focus:border-zinc-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
              />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-200 pt-4 dark:border-zinc-800">
          <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
            После сохранения нажмите «Применить на VPS» — реальные ключи REALITY соберутся
            с выходных серверов и применятся на Xray входного сервера.
          </div>
          <button
            type="submit"
            disabled={!canCreate || saving}
            className="inline-flex items-center gap-2 rounded-lg bg-zinc-900 px-4 py-2 text-xs font-medium text-white transition hover:bg-zinc-700 disabled:cursor-not-allowed disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
          >
            {saving && <RefreshCw className="h-3.5 w-3.5 animate-spin" />}
            {editingId ? "Сохранить изменения" : "Сохранить цепочку"}
          </button>
        </div>
      </form>

      {/* Saved Cascades List */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            Сохранённые цепочки ({cascades.length})
          </h2>
          <button
            type="button"
            onClick={() => void loadData()}
            className="inline-flex items-center gap-1 text-xs text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Обновить
          </button>
        </div>

        {loading && cascades.length === 0 ? (
          <div className="rounded-xl border border-zinc-200 bg-white p-6 text-center text-xs text-zinc-500 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
            Загрузка цепочек...
          </div>
        ) : cascades.length === 0 ? (
          <div className="rounded-xl border border-dashed border-zinc-300 bg-white/60 p-8 text-center text-xs text-zinc-500 dark:border-zinc-800 dark:bg-zinc-900/40 dark:text-zinc-400">
            Пока нет ни одной каскадной цепочки. Добавьте второй VPS, выберите{" "}
            <strong>Сервер 1 (Входной)</strong> и <strong>Сервер 2 (Выходной)</strong>{" "}
            выше и сохраните маршрут.
          </div>
        ) : (
          <div className="space-y-3">
            {cascades.map((item) => (
              <div
                key={item.id}
                className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-xs dark:border-zinc-800 dark:bg-zinc-900"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                        {item.name}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          item.status === "active"
                            ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                            : item.enabled
                              ? "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                              : "bg-zinc-200 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"
                        }`}
                      >
                        {item.status === "active"
                          ? "Активен на VPS"
                          : item.enabled
                            ? "Готов (не применён)"
                            : "Выключен"}
                      </span>
                      <span className="rounded-full bg-zinc-100 px-2 py-0.5 font-mono text-[11px] text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                        {item.transport === "vless_reality" ? "VLESS REALITY" : "AmneziaWG"} · MTU{" "}
                        {item.mtu}
                      </span>
                      {item.publish_in_subscription && (
                        <span className="rounded-full border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                          В подписке: {item.subscription_label || `${item.exit_server_name} · Каскад`}
                        </span>
                      )}
                      {item.entry_failover_active ? (
                        <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                          <ShieldAlert className="h-3 w-3" />
                          Аварийный резерв (прямой)
                        </span>
                      ) : (
                        item.publish_in_subscription &&
                        item.entry_failover_enabled && (
                          <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400">
                            Авто-резерв входа: вкл
                          </span>
                        )
                      )}
                    </div>

                    {/* Chain flow strip */}
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-zinc-50 px-2.5 py-1 text-zinc-600 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-400">
                        <Smartphone className="h-3 w-3" />
                        Клиент
                      </span>
                      <ArrowRight className="h-3.5 w-3.5 text-zinc-400" />
                      <span className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 font-medium text-sky-700 dark:text-sky-300">
                        <Server className="h-3 w-3" />
                        1: {item.entry_server_name}
                      </span>
                      <ArrowRight className="h-3.5 w-3.5 text-zinc-400" />
                      <span className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 font-medium text-emerald-700 dark:text-emerald-300">
                        <Globe className="h-3 w-3" />
                        2: {item.exit_server_name}
                      </span>
                      {item.backup_exit_server_id && (
                        <>
                          <span className="text-[11px] text-zinc-400">+</span>
                          <span className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 font-medium text-amber-700 dark:text-amber-300">
                            <Shield className="h-3 w-3" />
                            Резерв: {item.backup_exit_server_name}
                            {item.failover_enabled && ` (${item.failover_timeout_sec}s)`}
                          </span>
                        </>
                      )}
                    </div>

                    <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                      Маршрут: {ROUTING_MODE_LABELS[item.routing_mode].title}
                      {item.service_routes && Object.keys(item.service_routes).length > 0 && (
                        <span>
                          {" "}
                          · Спец-маршрутов: {Object.keys(item.service_routes).length}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {item.status === "active" ? (
                      <button
                        type="button"
                        disabled={deployBusyId !== null}
                        onClick={() =>
                          setConfirmAction({
                            title: `Отключить каскад «${item.name}» на VPS?`,
                            description: item.publish_in_subscription
                              ? `Изолированный вход каскада на «${item.entry_server_name}» будет снят, а профиль удалится из подписок. Прямые подключения и соседние каскады не затронутся.`
                              : `Xray на входном сервере «${item.entry_server_name}» будет переведён в прямой режим и перезапущен. Активные клиентские соединения кратковременно прервутся.`,
                            confirmLabel: "Отключить каскад",
                            danger: true,
                            run: () => handleClearLive(item),
                          })
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-500/20 disabled:opacity-50 dark:text-rose-300"
                      >
                        <PowerOff className="h-3.5 w-3.5" />
                        {deployBusyId === item.id ? "Отключаю..." : "Отключить на VPS"}
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={deployBusyId !== null || item.transport !== "vless_reality"}
                        onClick={() =>
                          setConfirmAction({
                            title: `Применить каскад «${item.name}» на VPS?`,
                            description: `На выходном сервере «${item.exit_server_name}» будет прописан служебный UUID моста, а Xray на «${item.entry_server_name}» и «${item.exit_server_name}» перезапустятся. Активные соединения кратковременно прервутся.`,
                            confirmLabel: "Применить на VPS",
                            run: () => handleApplyLive(item),
                          })
                        }
                        title={
                          item.transport !== "vless_reality"
                            ? "Живое применение поддерживается для VLESS REALITY"
                            : "Применить цепочку на Xray Сервера 1"
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-500 disabled:opacity-50"
                      >
                        <Rocket className="h-3.5 w-3.5" />
                        {deployBusyId === item.id ? "Применяю..." : "Применить на VPS"}
                      </button>
                    )}
                    {item.status === "active" && item.publish_in_subscription && (
                      <button
                        type="button"
                        disabled={deployBusyId !== null}
                        onClick={() =>
                          void handleToggleEntryFailover(item, !item.entry_failover_active)
                        }
                        title={
                          item.entry_failover_active
                            ? "Вернуть профиль подписки в штатный каскад через Сервер 1"
                            : "Переключить профиль подписки напрямую на Сервер 2 (минуя Сервер 1)"
                        }
                        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
                          item.entry_failover_active
                            ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:text-emerald-300"
                            : "border-amber-500/40 bg-amber-500/10 text-amber-700 hover:bg-amber-500/20 dark:text-amber-300"
                        }`}
                      >
                        <ShieldAlert className="h-3.5 w-3.5" />
                        {item.entry_failover_active ? "Вернуть каскад" : "На резерв"}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void handlePreview(item)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-200 dark:hover:bg-zinc-800"
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      Конфиг Xray
                    </button>
                    <button
                      type="button"
                      onClick={() => startEdit(item)}
                      className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-200 dark:hover:bg-zinc-800"
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                      Изменить
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleToggleEnabled(item)}
                      className="rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-200 dark:hover:bg-zinc-800"
                    >
                      {item.enabled ? "Выкл" : "Вкл"}
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setConfirmAction({
                          title: `Удалить каскад «${item.name}»?`,
                          description:
                            item.status === "active"
                              ? "Каскад активен на VPS: он будет отключён на входном сервере (трафик пойдёт напрямую), затем цепочка удалится из панели."
                              : "Цепочка будет удалена из базы панели. На VPS ничего не меняется.",
                          confirmLabel: "Удалить",
                          danger: true,
                          run: () => handleDelete(item),
                        })
                      }
                      title="Удалить цепочку"
                      className="rounded-lg border border-zinc-200 p-1.5 text-zinc-500 transition hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-500 dark:border-zinc-700"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Xray Blueprint Preview Modal */}
      {previewTitle && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl border border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900">
            <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-3.5 dark:border-zinc-800">
              <div className="truncate pr-4 text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                {previewTitle}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void copyPreview()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-900 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
                >
                  {copiedPreview ? (
                    <>
                      <Check className="h-3.5 w-3.5" />
                      Скопировано
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      Копировать JSON
                    </>
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => setPreviewTitle(null)}
                  className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <pre className="flex-1 overflow-auto p-5 font-mono text-xs leading-relaxed text-zinc-800 dark:text-zinc-200">
              {previewJson}
            </pre>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={confirmAction?.title ?? ""}
        description={confirmAction?.description ?? ""}
        confirmLabel={confirmAction?.confirmLabel ?? "Подтвердить"}
        danger={confirmAction?.danger}
        busy={deployBusyId !== null}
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
