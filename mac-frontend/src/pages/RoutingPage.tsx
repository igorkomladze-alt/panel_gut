import { useCallback, useEffect, useState } from "react";
import QRCode from "qrcode";
import { Check, Copy, Router, Save, Send, ShieldCheck, Smartphone, Wifi } from "lucide-react";
import { api } from "../api/client";
import { ConfirmDialog } from "../components/ui";
import {
  checkedTargetAfterProbe,
  keeneticConfirmText,
  keeneticPushBody,
  routingApplyAllowed,
  routingApplyBlockReason,
  type RoutingTargetCheck,
} from "../routing/applyReady";
import type {
  ClientRecord,
  KeeneticProfile,
  KeeneticTestResult,
  RoutingCategory,
  RoutingMode,
  SSHHostEntry,
  ServerItem,
} from "../types";

interface RoutingPageProps {
  server?: ServerItem | null;
}

export function RoutingPage({ server }: RoutingPageProps) {
  const [categories, setCategories] = useState<RoutingCategory[]>([]);
  const [mode, setMode] = useState<RoutingMode>("only_selected_via_vpn");
  const [selectedCategories, setSelectedCategories] = useState<string[]>([]);
  const [customVpn, setCustomVpn] = useState("");
  const [customDirect, setCustomDirect] = useState("");
  const [previewJson, setPreviewJson] = useState("");
  const [happDeeplink, setHappDeeplink] = useState("");
  const [happQrUrl, setHappQrUrl] = useState("");
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copiedHapp, setCopiedHapp] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Keenetic direct SSH push state
  const [clients, setClients] = useState<ClientRecord[]>([]);
  const [keenetic, setKeenetic] = useState<KeeneticProfile>({
    ssh_target: "root@192.168.1.1",
    port: 222,
    configs_dir: "/opt/etc/xray/configs",
    restart_command: "xkeen -restart",
    auto_backup: true,
  });
  const [keeneticClientId, setKeeneticClientId] = useState("");
  const [pushOutbounds, setPushOutbounds] = useState(true);
  const [pushRouting, setPushRouting] = useState(true);
  const [keeneticBusy, setKeeneticBusy] = useState<string | null>(null);
  const [keeneticTest, setKeeneticTest] = useState<KeeneticTestResult | null>(null);
  const [sshAliases, setSshAliases] = useState<SSHHostEntry[]>([]);
  const [confirmPushOpen, setConfirmPushOpen] = useState(false);
  const [checkedTargetKey, setCheckedTargetKey] = useState("");
  const targetKey = `${keenetic.ssh_target}|${keenetic.port}|${server?.id ?? ""}`;

  const loadAll = useCallback(async () => {
    try {
      const [cats, preview, kProf, clientList, aliases] = await Promise.all([
        api.routingCategories(),
        api.routingPreview(),
        api.getKeeneticProfile(),
        api.listClients(),
        api.sshAliases().catch(() => [] as SSHHostEntry[]),
      ]);
      setCategories(cats);
      setMode(preview.profile.mode);
      setSelectedCategories(preview.profile.categories);
      setCustomVpn(preview.profile.custom_vpn_domains.join("\n"));
      setCustomDirect(preview.profile.custom_direct_domains.join("\n"));
      setPreviewJson(preview.xkeen_05_routing_json);
      setHappDeeplink(preview.happ_routing_deeplink);
      setKeenetic(kProf);
      setClients(clientList);
      setSshAliases(aliases);
      setKeeneticClientId((prev) => prev || clientList[0]?.id || "");
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка загрузки маршрутизации");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!happDeeplink) {
      setHappQrUrl("");
      return;
    }
    QRCode.toDataURL(happDeeplink, {
      width: 360,
      margin: 2,
      errorCorrectionLevel: "L",
    })
      .then(setHappQrUrl)
      .catch(() => setHappQrUrl(""));
  }, [happDeeplink]);

  const toggleCategory = (id: string) => {
    setSelectedCategories((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleSave = async () => {
    setSaving(true);
    setNotice(null);
    setError(null);
    try {
      await api.updateRoutingProfile({
        mode,
        categories: selectedCategories,
        custom_vpn_domains: customVpn
          .split(/\r?\n|,/)
          .map((s) => s.trim())
          .filter(Boolean),
        custom_direct_domains: customDirect
          .split(/\r?\n|,/)
          .map((s) => s.trim())
          .filter(Boolean),
      });
      const preview = await api.routingPreview();
      setPreviewJson(preview.xkeen_05_routing_json);
      setHappDeeplink(preview.happ_routing_deeplink);
      setNotice(
        "Правила сохранены: обновились QR для Happ (телефон) и 05_routing.json для Keenetic XKeen."
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить профиль");
    } finally {
      setSaving(false);
    }
  };

  const handleCopy = async () => {
    await navigator.clipboard.writeText(previewJson);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const handleCopyHapp = async () => {
    await navigator.clipboard.writeText(happDeeplink);
    setCopiedHapp(true);
    setTimeout(() => setCopiedHapp(false), 1800);
  };

  const handleSaveKeenetic = async () => {
    setKeeneticBusy("save");
    setError(null);
    setNotice(null);
    try {
      const saved = await api.saveKeeneticProfile(keenetic);
      setKeenetic(saved);
      setNotice("Профиль роутера Keenetic сохранён.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка сохранения профиля Keenetic");
    } finally {
      setKeeneticBusy(null);
    }
  };

  const handleTestKeenetic = async () => {
    setKeeneticBusy("test");
    setError(null);
    setNotice(null);
    try {
      await api.saveKeeneticProfile(keenetic);
      const res = await api.testKeenetic();
      setKeeneticTest(res);
      const check: RoutingTargetCheck = {
        reachable: res.reachable,
        configsDirExists: res.configs_dir_exists,
        xkeenInstalled: res.xkeen_installed,
        activeCore: res.active_core ?? "none",
        payload: "xray-json",
      };
      setCheckedTargetKey(checkedTargetAfterProbe(targetKey, check));
      if (!res.reachable) {
        setError(res.error || "Роутер Keenetic недоступен по SSH");
      } else if (!routingApplyAllowed(check)) {
        setError(routingApplyBlockReason(check));
      } else {
        setNotice(
          `Keenetic доступен (${res.ssh_target}:${res.port}). Каталог конфигов есть, XKeen установлен, ядро Xray.`
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка проверки Keenetic");
    } finally {
      setKeeneticBusy(null);
    }
  };

  const handlePushKeenetic = async () => {
    setKeeneticBusy("push");
    setError(null);
    setNotice(null);
    try {
      await api.saveKeeneticProfile(keenetic);
      const res = await api.pushKeenetic(
        keeneticPushBody({
          clientId: keeneticClientId,
          serverId: server?.id ?? null,
          pushOutbounds: pushOutbounds,
          pushRouting: pushRouting,
        })
      );
      if (res.ok) {
        setNotice(
          `Отправлено на Keenetic: ${res.pushed_files.join(", ")}.` +
            (res.backup_dir ? ` Бэкап: ${res.backup_dir}.` : "") +
            ` XKeen: ${res.restart_output}`
        );
      } else {
        setError(res.error || "Ошибка отправки конфигов на Keenetic");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка деплоя на Keenetic");
    } finally {
      setKeeneticBusy(null);
    }
  };

  const vpnCategories = categories.filter((c) => c.direction_hint === "vpn");
  const selectedClient = clients.find((item) => item.id === keeneticClientId);
  const targetCheck: RoutingTargetCheck = {
    reachable: Boolean(keeneticTest?.reachable),
    configsDirExists: Boolean(keeneticTest?.configs_dir_exists),
    xkeenInstalled: Boolean(keeneticTest?.xkeen_installed),
    activeCore: keeneticTest?.active_core ?? "none",
    payload: "xray-json",
  };
  const applyReady = routingApplyAllowed(targetCheck) && checkedTargetKey === targetKey;
  const confirmCopy = keeneticConfirmText({
    sshTarget: keenetic.ssh_target,
    port: keenetic.port,
    configsDir: keenetic.configs_dir,
    restartCommand: keenetic.restart_command,
    fileNames: [
      pushOutbounds ? "04_outbounds.json" : "",
      pushRouting ? "05_routing.json" : "",
    ],
    serverName: server?.name ?? null,
    clientName: selectedClient?.name ?? null,
  });
  const keeneticHostPart = (
    keenetic.ssh_target.includes("@")
      ? keenetic.ssh_target.split("@").slice(1).join("@")
      : keenetic.ssh_target
  )
    .trim()
    .toLowerCase();
  const blockedAliasMatch = sshAliases.find(
    (entry) =>
      entry.blocked &&
      keeneticHostPart.length > 0 &&
      (entry.alias.toLowerCase() === keeneticHostPart ||
        entry.hostname.toLowerCase() === keeneticHostPart)
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
            Маршрутизация, обход РКН и списки сайтов
          </h1>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            Готовые базы <code className="font-mono">russia-v2ray-rules-dat</code> /{" "}
            <code className="font-mono">itdoginfo</code> для роутера Keenetic + XKeen (
            <code className="font-mono">05_routing.json</code>) и Mihomo
          </p>
        </div>

        <button
          type="button"
          disabled={saving}
          onClick={() => void handleSave()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-900 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
        >
          <Save className="h-3.5 w-3.5" />
          {saving ? "Сохраняю..." : "Сохранить правила"}
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-700 dark:text-rose-300">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-300">
          {notice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <button
          type="button"
          onClick={() => setMode("only_selected_via_vpn")}
          className={`rounded-2xl border p-4 text-left transition ${
            mode === "only_selected_via_vpn"
              ? "border-zinc-900 bg-white shadow-xs dark:border-zinc-100 dark:bg-zinc-900"
              : "border-zinc-200 bg-white/60 hover:border-zinc-300 dark:border-zinc-800 dark:bg-zinc-900/40"
          }`}
        >
          <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            Режим A: Только выбранное через VPN (рекомендуется для Keenetic)
          </div>
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            Обычный трафик (банки, Госуслуги, игры, РФ-сайты) идёт напрямую от провайдера; через VPN
            идут только отмеченные категории и твои домены.
          </p>
        </button>

        <button
          type="button"
          onClick={() => setMode("all_except_direct")}
          className={`rounded-2xl border p-4 text-left transition ${
            mode === "all_except_direct"
              ? "border-zinc-900 bg-white shadow-xs dark:border-zinc-100 dark:bg-zinc-900"
              : "border-zinc-200 bg-white/60 hover:border-zinc-300 dark:border-zinc-800 dark:bg-zinc-900/40"
          }`}
        >
          <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            Режим B: Всё через VPN, кроме РФ и исключений
          </div>
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            Весь зарубежный трафик идёт через VPN, а домены <code className="font-mono">.ru / .su / .рф</code>,{" "}
            <code className="font-mono">geoip:ru</code>, банки и локальные сети выходят напрямую.
          </p>
        </button>
      </div>

      {mode === "only_selected_via_vpn" ? (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            Какие категории пускать через VPN
          </h2>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-4">
            {vpnCategories.map((cat) => {
              const checked = selectedCategories.includes(cat.id);
              return (
                <label
                  key={cat.id}
                  className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3.5 transition ${
                    checked
                      ? "border-zinc-900 bg-white dark:border-zinc-200 dark:bg-zinc-900"
                      : "border-zinc-200 bg-white/70 dark:border-zinc-800 dark:bg-zinc-900/40"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleCategory(cat.id)}
                    className="mt-0.5 rounded"
                  />
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                      {cat.title}
                    </div>
                    <div className="mt-0.5 text-[11px] text-zinc-500 dark:text-zinc-400">
                      {cat.description}
                    </div>
                  </div>
                </label>
              );
            })}
          </div>
        </section>
      ) : (
        <section className="flex items-start gap-3 rounded-2xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-xs text-emerald-800 dark:text-emerald-200">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <div className="font-semibold">
              Автоматическое правило для Режима B активно
            </div>
            <p className="mt-1 text-emerald-700/90 dark:text-emerald-300/90">
              Весь зарубежный интернет (YouTube, Instagram, Discord, AI и др.) уже идёт через VPN.
              Напрямую без VPN автоматически исключены: локальные сети (<code className="font-mono">geoip:private</code>),{" "}
              <code className="font-mono">.ru / .su / .рф</code>, <code className="font-mono">geoip:ru</code>,{" "}
              <code className="font-mono">geosite:category-ru</code>, Яндекс, банки РФ, Госуслуги, Ozon, Wildberries и Avito.
              Нажмите «Сохранить правила» и при желании добавьте точечные исключения ниже.
            </p>
          </div>
        </section>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/50">
          <label className="block text-xs font-semibold text-zinc-900 dark:text-zinc-100">
            Всегда через VPN (по одному домену в строке)
          </label>
          <textarea
            rows={5}
            value={customVpn}
            onChange={(e) => setCustomVpn(e.target.value)}
            placeholder={"medium.com\nnotion.so"}
            className="mt-2 w-full rounded-lg border border-zinc-300 bg-zinc-50 p-2.5 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
          />
        </div>

        <div className="rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/50">
          <label className="block text-xs font-semibold text-zinc-900 dark:text-zinc-100">
            Всегда напрямую без VPN (доп. исключения)
          </label>
          <textarea
            rows={5}
            value={customDirect}
            onChange={(e) => setCustomDirect(e.target.value)}
            placeholder={"my-home-nas.local\nsberbank.ru"}
            className="mt-2 w-full rounded-lg border border-zinc-300 bg-zinc-50 p-2.5 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
          />
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <section className="flex flex-col items-center justify-between rounded-2xl border border-zinc-200 bg-white p-5 dark:border-zinc-800 dark:bg-zinc-900/50">
          <div className="w-full">
            <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              <Smartphone className="h-4 w-4" />
              QR маршрутизации для Happ
            </div>
            <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
              Отсканируй в Happ (iPhone / Mac / Android) — профиль маршрутизации добавится и включится автоматически.
            </p>
          </div>

          {happQrUrl && (
            <div className="my-4 rounded-xl border border-zinc-200 bg-white p-4">
              <img
                src={happQrUrl}
                alt="QR правил маршрутизации Happ"
                className="h-72 w-72 object-contain"
                style={{ imageRendering: "pixelated" }}
              />
            </div>
          )}

          <button
            type="button"
            onClick={() => void handleCopyHapp()}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-zinc-900 px-3 py-2 text-xs font-medium text-white hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
          >
            {copiedHapp ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            {copiedHapp ? "Ссылка скопирована" : "Копировать happ://routing/onadd/..."}
          </button>
        </section>

        <section className="rounded-2xl border border-zinc-200 bg-white p-5 lg:col-span-2 dark:border-zinc-800 dark:bg-zinc-900/50">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                1. Предпросмотр Keenetic XKeen <code className="font-mono">05_routing.json</code>
              </h2>
              <p className="text-xs text-zinc-500 dark:text-zinc-400">
                Кладётся в <code className="font-mono">/opt/etc/xray/configs/05_routing.json</code> на
                роутере Keenetic
              </p>
            </div>
            <button
              type="button"
              onClick={() => void handleCopy()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Скопировано" : "Копировать JSON"}
            </button>
          </div>
          <pre className="mt-3 max-h-72 overflow-auto rounded-xl bg-zinc-100 p-3 font-mono text-[11px] text-zinc-800 dark:bg-zinc-950 dark:text-zinc-200">
            {previewJson}
          </pre>
        </section>
      </div>

      {/* Direct SSH push to local Keenetic / XKeen router */}
      <section className="space-y-4 rounded-2xl border border-zinc-200 bg-white p-5 dark:border-zinc-800 dark:bg-zinc-900/50">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              <Router className="h-4 w-4" />
              Предпросмотр → проверить цели → применить
            </h2>
            <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
              Локальные правила уже сохранены отдельно. На роутер файлы уходят только после проверки цели.
              {server
                ? ` VPS «${server.name}»: ${
                    server.tunnel?.state === "connected"
                      ? "туннель открыт"
                      : server.tunnel?.state === "connecting"
                        ? "туннель подключается"
                        : server.tunnel?.state === "error"
                          ? "ошибка туннеля"
                          : "туннель закрыт"
                  }.`
                : " VPS не выбран."}{" "}
              Роутер: <code className="font-mono">{keenetic.ssh_target || "не задан"}:{keenetic.port}</code>.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={keeneticBusy !== null || Boolean(blockedAliasMatch)}
              onClick={() => void handleSaveKeenetic()}
              className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              Сохранить
            </button>
            <button
              type="button"
              disabled={keeneticBusy !== null || Boolean(blockedAliasMatch)}
              onClick={() => void handleTestKeenetic()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              <Wifi className="h-3.5 w-3.5" />
              {keeneticBusy === "test" ? "Проверяю..." : "2. Проверить цели"}
            </button>
            <button
              type="button"
              disabled={
                keeneticBusy !== null ||
                Boolean(blockedAliasMatch) ||
                (!pushOutbounds && !pushRouting) ||
                !applyReady
              }
              title={
                applyReady
                  ? "Записать проверенные файлы на роутер"
                  : "Сначала проверьте цель: нужен каталог, XKeen и ядро Xray"
              }
              onClick={() => setConfirmPushOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
            >
              <Send className="h-3.5 w-3.5" />
              {keeneticBusy === "push" ? "Применяю..." : "3. Применить"}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
          <div>
            <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
              SSH-адрес или alias
            </label>
            <input
              list="keenetic-ssh-aliases"
              value={keenetic.ssh_target}
              onChange={(e) =>
                setKeenetic((p) => ({ ...p, ssh_target: e.target.value }))
              }
              placeholder="root@192.168.1.1"
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-2 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            />
            <datalist id="keenetic-ssh-aliases">
              {sshAliases
                .filter((entry) => !entry.blocked)
                .map((entry) => (
                  <option key={entry.alias} value={entry.alias} />
                ))}
            </datalist>
            {blockedAliasMatch && (
              <p className="mt-1 text-[11px] text-rose-600 dark:text-rose-400">
                ⛔ {blockedAliasMatch.blocked_reason || "Боевой хост заблокирован"}
              </p>
            )}
          </div>
          <div>
            <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
              SSH-порт Entware
            </label>
            <input
              type="number"
              min={1}
              max={65535}
              value={keenetic.port}
              onChange={(e) =>
                setKeenetic((p) => ({ ...p, port: Number(e.target.value) || 222 }))
              }
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-2 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
              Каталог конфигов
            </label>
            <input
              value={keenetic.configs_dir}
              onChange={(e) =>
                setKeenetic((p) => ({ ...p, configs_dir: e.target.value }))
              }
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-2 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
              Команда рестарта
            </label>
            <select
              value={keenetic.restart_command}
              onChange={(e) =>
                setKeenetic((p) => ({
                  ...p,
                  restart_command: e.target.value as KeeneticProfile["restart_command"],
                }))
              }
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-zinc-50 px-2.5 py-2 text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            >
              <option value="xkeen -restart">xkeen -restart</option>
              <option value="/opt/etc/init.d/S99xkeen restart">S99xkeen restart</option>
              <option value="none">Без перезапуска</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-zinc-600 dark:text-zinc-400">
              Клиент (для 04_outbounds)
            </label>
            <select
              value={keeneticClientId}
              onChange={(e) => setKeeneticClientId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-zinc-50 px-2.5 py-2 text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            >
              {clients.length === 0 ? (
                <option value="">Нет клиентов</option>
              ) : (
                clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))
              )}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-5 text-xs text-zinc-700 dark:text-zinc-300">
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={pushOutbounds}
              onChange={(e) => setPushOutbounds(e.target.checked)}
              className="rounded"
            />
            Отправить <code className="font-mono">04_outbounds.json</code>
          </label>
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={pushRouting}
              onChange={(e) => setPushRouting(e.target.checked)}
              className="rounded"
            />
            Отправить <code className="font-mono">05_routing.json</code>
          </label>
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={keenetic.auto_backup}
              onChange={(e) =>
                setKeenetic((p) => ({ ...p, auto_backup: e.target.checked }))
              }
              className="rounded"
            />
            Бэкапить старые файлы перед заменой
          </label>
          {applyReady && (
            <span className="ml-auto rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
              SSH OK · ядро Xray · /opt: {keeneticTest?.opt_disk || "ok"}
            </span>
          )}
        </div>
      </section>

      <ConfirmDialog
        open={confirmPushOpen}
        title={confirmCopy.title}
        description={confirmCopy.description}
        confirmLabel="Отправить на Keenetic"
        busy={keeneticBusy === "push"}
        onConfirm={() => {
          setConfirmPushOpen(false);
          void handlePushKeenetic();
        }}
        onCancel={() => setConfirmPushOpen(false)}
      />
    </div>
  );
}
