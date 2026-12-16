import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { Check, Copy, Download, Router, Smartphone, X } from "lucide-react";
import { api } from "../api/client";
import { useDialogA11y } from "./ui";
import type { SubscriptionBundle } from "../types";

interface QrModalProps {
  bundle: SubscriptionBundle | null;
  clientId?: string | null;
  serverId?: string | null;
  onClose: () => void;
}

type ExportTab =
  | "sub"
  | "vless"
  | "vision"
  | "hysteria2"
  | "https_proxy"
  | "happ_routing"
  | "xkeen_outbounds"
  | "xkeen_routing"
  | "mihomo"
  | "amneziawg";

type ExportGroup = "phone" | "router";

export function QrModal({ bundle, clientId, serverId, onClose }: QrModalProps) {
  const [group, setGroup] = useState<ExportGroup>("phone");
  const [tab, setTab] = useState<ExportTab>("sub");
  const [qrDataUrl, setQrDataUrl] = useState<string>("");
  const [awgConf, setAwgConf] = useState<string>("");
  const [extraNote, setExtraNote] = useState<string>("");
  const [copied, setCopied] = useState(false);
  const dialogRef = useDialogA11y(Boolean(bundle), onClose);

  useEffect(() => {
    if (!bundle) return;
    setGroup("phone");
    setTab(bundle.sub_url ? "sub" : "vless");
    setAwgConf("");
    setExtraNote("");
  }, [bundle]);

  useEffect(() => {
    if (!bundle) return;
    if (tab === "amneziawg" && !awgConf && clientId) {
      api
        .clientAmneziaWG(clientId, serverId)
        .then((res) => {
          setAwgConf(res.conf);
          setExtraNote(
            res.enabled
              ? `Профиль ${res.filename} (${res.awg_ip}) — отсканируйте QR в приложении AmneziaWG / AmneziaVPN на телефоне или скачайте .conf для Keenetic.`
              : "Включите сервис AmneziaWG на Dashboard, чтобы активировать туннель."
          );
        })
        .catch((err) => setAwgConf(`Ошибка загрузки AmneziaWG: ${err instanceof Error ? err.message : ""}`));
    }
  }, [bundle, tab, awgConf, clientId, serverId]);

  const activeValue = !bundle
    ? ""
    : tab === "sub"
      ? (bundle.sub_url ?? bundle.subscription_base64)
      : tab === "vless"
        ? (bundle.vless_uri ?? bundle.uris[0] ?? "")
        : tab === "vision"
          ? (bundle.vless_vision_uri ?? bundle.vless_uri ?? "")
          : tab === "hysteria2"
            ? (bundle.hysteria2_uri ?? "")
            : tab === "https_proxy"
              ? (bundle.https_proxy_uri ?? "")
              : tab === "happ_routing"
                ? bundle.happ_routing_deeplink
                : tab === "xkeen_outbounds"
                  ? bundle.xkeen_04_outbounds_json
                  : tab === "xkeen_routing"
                    ? bundle.xkeen_05_routing_json
                    : tab === "mihomo"
                      ? bundle.mihomo_yaml
                      : awgConf;

  const isRouterCode =
    tab === "xkeen_outbounds" ||
    tab === "xkeen_routing" ||
    tab === "mihomo" ||
    tab === "https_proxy";

  const canRenderQr =
    Boolean(bundle) &&
    Boolean(activeValue) &&
    !isRouterCode &&
    (tab !== "amneziawg" || activeValue.includes("[Interface]"));

  useEffect(() => {
    if (!canRenderQr) {
      setQrDataUrl("");
      return;
    }
    QRCode.toDataURL(activeValue, {
      width: 360,
      margin: 2,
      errorCorrectionLevel: "L",
    })
      .then(setQrDataUrl)
      .catch(() => setQrDataUrl(""));
  }, [canRenderQr, activeValue]);

  if (!bundle) return null;

  const copyActive = async () => {
    await navigator.clipboard.writeText(activeValue);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const downloadAwgConf = () => {
    const blob = new Blob([activeValue], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${bundle.client_name}-amneziawg.conf`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const tabs: { id: ExportTab; label: string; group: ExportGroup; show: boolean }[] = [
    { id: "sub", label: bundle.sub_url ? "Ссылка подписки" : "Base64 Happ/Hiddify", group: "phone", show: true },
    { id: "vless", label: "VLESS XHTTP", group: "phone", show: Boolean(bundle.vless_uri) },
    { id: "vision", label: "VLESS Vision", group: "phone", show: Boolean(bundle.vless_vision_uri) },
    { id: "hysteria2", label: "Hysteria2", group: "phone", show: Boolean(bundle.hysteria2_uri) },
    { id: "https_proxy", label: "HTTPS-прокси", group: "phone", show: Boolean(bundle.https_proxy_uri) },
    { id: "happ_routing", label: "Маршрутизация Happ", group: "phone", show: Boolean(bundle.happ_routing_deeplink) },
    { id: "amneziawg", label: "AmneziaWG", group: "phone", show: Boolean(clientId) },
    { id: "xkeen_outbounds", label: "XKeen 04_outbounds", group: "router", show: Boolean(bundle.xkeen_04_outbounds_json) },
    { id: "xkeen_routing", label: "XKeen 05_routing", group: "router", show: Boolean(bundle.xkeen_05_routing_json) },
    { id: "mihomo", label: "Mihomo YAML", group: "router", show: Boolean(bundle.mihomo_yaml) },
  ];
  const visibleTabs = tabs.filter((item) => item.show && item.group === group);
  const pendingNodes = bundle.pending_publication ?? [];

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label={`Экспорт и QR · ${bundle.client_name}`}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs outline-none"
    >
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col rounded-2xl border border-zinc-200 bg-white p-6 shadow-xl dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
              {group === "phone" ? "Ссылка и QR для телефона" : "Настройки роутера"} · {bundle.client_name}
            </h3>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {group === "phone"
                ? "Ссылка и QR для Happ, Hiddify или AmneziaWG"
                : "Файлы Keenetic + XKeen и Mihomo"}
            </p>
            {bundle.included_servers && bundle.included_servers.length > 0 && (
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                {bundle.included_servers.map((srvLabel, idx) => {
                  const isFailover = /резерв|failover/i.test(srvLabel);
                  const isCascade = !isFailover && /каскад|мост|cascade/i.test(srvLabel);
                  return (
                    <span
                      key={`${srvLabel}-${idx}`}
                      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        isFailover
                          ? "border border-amber-500/35 bg-amber-500/15 text-amber-700 dark:text-amber-300"
                          : isCascade
                            ? "border border-sky-500/35 bg-sky-500/15 text-sky-700 dark:text-sky-300"
                            : "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300"
                      }`}
                    >
                      {srvLabel}
                    </span>
                  );
                })}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="rounded-lg p-1 text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2">
          <button
            type="button"
            onClick={() => {
              setGroup("phone");
              setTab(bundle.sub_url ? "sub" : "vless");
            }}
            className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium ${
              group === "phone"
                ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-950"
                : "bg-zinc-100 text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300"
            }`}
          >
            <Smartphone className="h-3.5 w-3.5" />
            Ссылка и QR для телефона
          </button>
          <button
            type="button"
            onClick={() => {
              setGroup("router");
              const first = tabs.find((item) => item.group === "router" && item.show);
              if (first) setTab(first.id);
            }}
            className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium ${
              group === "router"
                ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-950"
                : "bg-zinc-100 text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300"
            }`}
          >
            <Router className="h-3.5 w-3.5" />
            Настройки роутера
          </button>
        </div>

        {pendingNodes.length > 0 && (
          <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
            Публикация ещё ожидается на {pendingNodes.map((name) => `«${name}»`).join(", ")}.
          </div>
        )}

        {group === "router" && visibleTabs.length === 0 && (
          <p className="mt-3 text-xs text-zinc-500 dark:text-zinc-400">
            Файлов роутера для этого клиента нет.
          </p>
        )}

        {visibleTabs.length > 1 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {visibleTabs.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`rounded-lg px-2.5 py-1.5 text-xs font-medium ${
                  tab === item.id
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-950"
                    : "bg-zinc-100 text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300"
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        )}

        <div className="mt-4 flex flex-1 flex-col gap-4 overflow-y-auto">
          {!isRouterCode && qrDataUrl && (
            <div className="flex justify-center">
              <div className="rounded-xl border border-zinc-200 bg-white p-4">
                <img
                  src={qrDataUrl}
                  alt="QR-код подключения"
                  className="h-64 w-64 object-contain"
                  style={{ imageRendering: "pixelated" }}
                />
              </div>
            </div>
          )}

          {tab === "xkeen_outbounds" && (
            <div className="rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
              Сохраните на Keenetic в <code className="font-mono">/opt/etc/xray/configs/04_outbounds.json</code> и выполните <code className="font-mono">xkeen -restart</code>.
            </div>
          )}
          {tab === "xkeen_routing" && (
            <div className="rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
              Сохраните на Keenetic в <code className="font-mono">/opt/etc/xray/configs/05_routing.json</code> (собрано по текущему режиму и спискам на вкладке «Маршрутизация / РКН»).
            </div>
          )}

          {tab === "amneziawg" && extraNote && (
            <div className="rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
              {extraNote}
            </div>
          )}

          <pre className="max-h-64 overflow-auto rounded-lg border border-zinc-200 bg-zinc-50 p-3 font-mono text-[11px] whitespace-pre-wrap break-all text-zinc-800 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200">
            {activeValue}
          </pre>

          <div className="font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
            Subscription-Userinfo: {bundle.subscription_userinfo_header}
          </div>
        </div>

        <div className="mt-4 flex items-center justify-between gap-3 border-t border-zinc-200 pt-4 dark:border-zinc-800">
          <p className="text-[11px] text-zinc-500 dark:text-zinc-400">
            {tab === "amneziawg"
              ? "Отсканируйте QR в AmneziaWG / AmneziaVPN на телефоне или скачайте .conf для роутера Keenetic."
              : isRouterCode
                ? "Готовый файл конфигурации для Keenetic + XKeen."
                : bundle.happ_import_hint}
          </p>
          <div className="flex shrink-0 items-center gap-2">
            {tab === "amneziawg" && activeValue.includes("[Interface]") && (
              <button
                type="button"
                onClick={downloadAwgConf}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 px-3 py-2 text-xs font-medium text-zinc-800 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                <Download className="h-3.5 w-3.5" />
                Скачать .conf
              </button>
            )}
            <button
              type="button"
              onClick={copyActive}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-zinc-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
            >
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Скопировано" : "Копировать"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
