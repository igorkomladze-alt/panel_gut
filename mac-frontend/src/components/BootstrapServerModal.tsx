import { useEffect, useState } from "react";
import {
  CheckCircle2,
  CircleDashed,
  Loader2,
  ShieldAlert,
  Wand2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { BootstrapReport, InstallJobStatus, ServerItem } from "../types";

interface BootstrapServerModalProps {
  server: ServerItem | null;
  open: boolean;
  onClose: () => void;
  onFinished: () => Promise<void>;
  onStarted?: (job: InstallJobStatus) => void;
}

export function BootstrapServerModal({
  server,
  open,
  onClose,
  onFinished,
  onStarted,
}: BootstrapServerModalProps) {
  const [installAgent, setInstallAgent] = useState(true);
  const [enableBbr, setEnableBbr] = useState(true);
  const [configureUfw, setConfigureUfw] = useState(false);
  const [autoConnect, setAutoConnect] = useState(true);
  const [autoDeployStack, setAutoDeployStack] = useState(true);
  const [syncClients, setSyncClients] = useState(true);
  const [issueTlsDomain, setIssueTlsDomain] = useState("");
  const [tlsEmail, setTlsEmail] = useState("");

  const [running, setRunning] = useState(false);
  const [report, setReport] = useState<BootstrapReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !server) return;
    setIssueTlsDomain(server.domain || "");
    setReport(null);
    setError(null);
  }, [open, server]);

  if (!open || !server) return null;

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    setRunning(true);
    setError(null);
    setReport(null);
    const body = {
      install_agent: installAgent,
      enable_bbr: enableBbr,
      configure_ufw: configureUfw,
      auto_connect: autoConnect,
      auto_deploy_stack: autoDeployStack,
      sync_clients: syncClients,
      issue_tls_domain: issueTlsDomain.trim(),
      tls_email: tlsEmail.trim(),
    };
    try {
      if (onStarted) {
        const job = await api.startBootstrapServer(server.id, body);
        onStarted(job);
        onClose();
        return;
      }
      const res = await api.bootstrapServer(server.id, body);
      setReport(res);
      await onFinished();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка авто-настройки VPS");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
      <div className="flex max-h-[90vh] w-full max-w-xl flex-col rounded-2xl border border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex items-center justify-between border-b border-zinc-200 px-6 py-4 dark:border-zinc-800">
          <div className="flex items-center gap-2">
            <Wand2 className="h-4 w-4 text-indigo-500" />
            <div>
              <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                Авто-настройка нового VPS · {server.name}
              </h2>
              <p className="font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                ssh {server.ssh_alias}
                {server.host ? ` · ${server.host}` : ""}
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={running}
            onClick={onClose}
            aria-label="Закрыть окно настройки"
            className="rounded-lg p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 disabled:opacity-40 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleRun(e)} className="flex-1 space-y-4 overflow-y-auto p-6">
          <p className="text-xs leading-relaxed text-zinc-600 dark:text-zinc-400">
            Мастер проверит чистый Ubuntu/Debian KVM по SSH, установит Docker и{" "}
            <code className="font-mono">vps-agent</code> строго на{" "}
            <code className="font-mono">127.0.0.1:7777</code>, включит BBR, откроет туннель,
            развернёт стек (HAProxy, NGINX с сайтом-заглушкой, Xray, Hysteria2, AmneziaWG) и
            опубликует подписки.
          </p>

          <div className="space-y-2 rounded-xl border border-zinc-200 bg-zinc-50 p-4 text-xs dark:border-zinc-800 dark:bg-zinc-900/50">
            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={installAgent}
                onChange={(e) => setInstallAgent(e.target.checked)}
                disabled={running}
                className="mt-0.5 rounded"
              />
              <div>
                <div className="font-medium text-zinc-900 dark:text-zinc-100">
                  1. Установить / обновить Docker и vps-agent (127.0.0.1:7777)
                </div>
                <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                  Загружает свежий vps-agent, сохраняет образ отката и проверяет healthcheck.
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={enableBbr}
                onChange={(e) => setEnableBbr(e.target.checked)}
                disabled={running}
                className="mt-0.5 rounded"
              />
              <div>
                <div className="font-medium text-zinc-900 dark:text-zinc-100">
                  2. Включить ускорение TCP BBR + fq
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={configureUfw}
                onChange={(e) => setConfigureUfw(e.target.checked)}
                disabled={running}
                className="mt-0.5 rounded"
              />
              <div>
                <div className="font-medium text-zinc-900 dark:text-zinc-100">
                  3. Hardening: SSH без пароля + UFW + fail2ban
                </div>
                <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                  Отключает вход по паролю (после проверки ключа), открывает SSH, TCP 80/443 и фактические UDP-порты стека, включает fail2ban.
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={autoConnect}
                onChange={(e) => setAutoConnect(e.target.checked)}
                disabled={running}
                className="mt-0.5 rounded"
              />
              <div>
                <div className="font-medium text-zinc-900 dark:text-zinc-100">
                  4. Открыть SSH-туннель к агенту
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={autoDeployStack}
                onChange={(e) => setAutoDeployStack(e.target.checked)}
                disabled={running || !autoConnect}
                className="mt-0.5 rounded"
              />
              <div>
                <div className="font-medium text-zinc-900 dark:text-zinc-100">
                  5. Развернуть VPN-стек и реалистичный сайт-заглушку
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={syncClients}
                onChange={(e) => setSyncClients(e.target.checked)}
                disabled={running || !autoConnect}
                className="mt-0.5 rounded"
              />
              <div>
                <div className="font-medium text-zinc-900 dark:text-zinc-100">
                  6. Синхронизировать клиентов и опубликовать подписки
                </div>
              </div>
            </label>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                Домен для Let's Encrypt TLS (опционально)
              </label>
              <input
                value={issueTlsDomain}
                onChange={(e) => setIssueTlsDomain(e.target.value)}
                disabled={running}
                placeholder="sub.example.com"
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                Email для Let's Encrypt (опционально)
              </label>
              <input
                value={tlsEmail}
                onChange={(e) => setTlsEmail(e.target.value)}
                disabled={running}
                placeholder="admin@example.com"
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
          </div>

          {error && (
            <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-700 dark:text-rose-300">
              {error}
            </div>
          )}

          {report && (
            <div className="space-y-1.5 rounded-xl border border-zinc-200 bg-zinc-50 p-3.5 dark:border-zinc-800 dark:bg-zinc-900/60">
              <div
                className={`text-xs font-semibold ${
                  report.ok
                    ? "text-emerald-700 dark:text-emerald-400"
                    : "text-amber-700 dark:text-amber-300"
                }`}
              >
                {report.ok
                  ? "Авто-настройка успешно завершена!"
                  : report.error || "Авто-настройка завершена с замечаниями"}
              </div>
              {report.steps.map((st) => {
                const Icon =
                  st.status === "ok"
                    ? CheckCircle2
                    : st.status === "fail"
                      ? ShieldAlert
                      : CircleDashed;
                const color =
                  st.status === "ok"
                    ? "text-emerald-600 dark:text-emerald-400"
                    : st.status === "fail"
                      ? "text-rose-500"
                      : "text-zinc-400";
                return (
                  <div key={st.id} className="flex items-start gap-2 text-xs">
                    <Icon className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${color}`} />
                    <div className="min-w-0 flex-1">
                      <span className="font-medium text-zinc-900 dark:text-zinc-100">
                        {st.title}:
                      </span>{" "}
                      <span className="text-zinc-600 dark:text-zinc-400">{st.detail}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              disabled={running}
              onClick={onClose}
              className="rounded-lg border border-zinc-300 px-4 py-2 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              Закрыть
            </button>
            <button
              type="submit"
              disabled={running}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {running ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Настраиваю VPS (до 2 мин)...
                </>
              ) : (
                <>
                  <Wand2 className="h-3.5 w-3.5" />
                  Запустить авто-настройку
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
