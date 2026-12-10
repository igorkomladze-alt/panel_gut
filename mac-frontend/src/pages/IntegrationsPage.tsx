import { useCallback, useEffect, useState } from "react";
import {
  Bot,
  Check,
  Copy,
  KeyRound,
  Laptop,
  Play,
  Server,
  Square,
  Terminal,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { Badge, Button, Card, ConfirmDialog, PageHeader, useToast } from "../components/ui";
import type {
  BotDeploymentMode,
  BotIntegrationStatus,
  BotRuntimeStatus,
  ServerItem,
} from "../types";

interface IntegrationsPageProps {
  server: ServerItem | null;
  servers: ServerItem[];
}

const INPUT_CLASS =
  "h-10 w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] px-3 font-mono text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] transition-colors focus:border-[var(--accent)]";

function indicatorTone(ok: boolean | null | undefined): "ok" | "err" | "neutral" {
  if (ok === true) return "ok";
  if (ok === false) return "err";
  return "neutral";
}

function indicatorText(ok: boolean | null | undefined, yes: string, no: string): string {
  if (ok === true) return yes;
  if (ok === false) return no;
  return "не проверен";
}

export function IntegrationsPage({ server, servers }: IntegrationsPageProps) {
  const toast = useToast();
  const [botInfo, setBotInfo] = useState<BotIntegrationStatus | null>(null);
  const [botRuntime, setBotRuntime] = useState<BotRuntimeStatus | null>(null);
  const [botMode, setBotMode] = useState<BotDeploymentMode>("local");
  const [botServerId, setBotServerId] = useState("");
  const [botTokenInput, setBotTokenInput] = useState("");
  const [botAdminIds, setBotAdminIds] = useState("");
  const [botBrand, setBotBrand] = useState("GutVPN");
  const [botSupport, setBotSupport] = useState("");
  const [botLogs, setBotLogs] = useState<string[] | null>(null);
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [copiedCmd, setCopiedCmd] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmAction, setConfirmAction] = useState<{
    title: string;
    description: string;
    confirmLabel: string;
    danger?: boolean;
    run: () => Promise<void>;
  } | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [botStatus, rt] = await Promise.all([
        api.getBotIntegration(),
        api.getBotRuntime(),
      ]);
      setBotInfo(botStatus);
      setBotRuntime(rt);
      setBotMode(rt.deployment_mode);
      setBotServerId((prev) => rt.server_id || prev || server?.id || servers[0]?.id || "");
      setBotAdminIds(rt.admin_tg_ids || "");
      setBotBrand(rt.brand_name || "GutVPN");
      setBotSupport(rt.support_contact || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить интеграции");
    }
  }, [server, servers]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleRotateBotToken = async () => {
    setBusy("bot-rotate");
    setError(null);
    try {
      const res = await api.rotateBotToken();
      setRevealedToken(res.token);
      toast.ok(res.message);
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка генерации токена Bot API";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleDisableBotToken = async () => {
    setBusy("bot-disable");
    setError(null);
    try {
      const res = await api.disableBotToken();
      setRevealedToken(null);
      toast.info(res.message);
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка сброса токена Bot API";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleStartBot = async () => {
    setBusy("bot-start");
    setError(null);
    try {
      const rt = await api.startBot({
        deployment_mode: botMode,
        server_id: botMode === "vps" ? botServerId || server?.id || null : null,
        bot_token: botTokenInput.trim() || undefined,
        admin_tg_ids: botAdminIds,
        brand_name: botBrand,
        support_contact: botSupport,
      });
      setBotRuntime(rt);
      setBotTokenInput("");
      toast.ok(
        rt.active_mode === "vps"
          ? `VPN-бот развёрнут и запущен на VPS (${rt.server_name ?? "сервер"}).`
          : "VPN-бот запущен локально на Mac."
      );
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось запустить VPN-бота";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleStopBot = async () => {
    setBusy("bot-stop");
    setError(null);
    try {
      const rt = await api.stopBot();
      setBotRuntime(rt);
      toast.info("VPN-бот остановлен.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось остановить VPN-бота";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleLoadBotLogs = async () => {
    setBusy("bot-logs");
    try {
      const res = await api.getBotLogs(80);
      setBotLogs(res.lines);
    } catch (err) {
      toast.err(err instanceof Error ? err.message : "Не удалось загрузить логи бота");
    } finally {
      setBusy(null);
    }
  };

  const copyText = async (key: string, value: string) => {
    await navigator.clipboard.writeText(value);
    setCopiedCmd(key);
    toast.ok("Скопировано в буфер обмена.");
    setTimeout(() => setCopiedCmd(null), 1600);
  };

  const showVpsIndicators = botMode === "vps" || botRuntime?.active_mode === "vps";

  return (
    <div className="space-y-5">
      <PageHeader
        title="Интеграции"
        meta="Telegram-бот и автозапуск панели на Mac. Настройки архива остаются на вкладке бэкапов."
      />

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

      <Card padding="md" className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <Bot className="h-5 w-5 text-[var(--accent)]" />
              <h2 className="text-base font-semibold text-[var(--text)]">
                Встроенный VPN-бот
              </h2>
              <Badge
                tone={
                  botRuntime?.state === "running"
                    ? "accent"
                    : botRuntime?.state === "error"
                      ? "err"
                      : "neutral"
                }
                dot
              >
                {botRuntime?.state === "running"
                  ? botRuntime.active_mode === "vps"
                    ? `Запущен на VPS · ${botRuntime.server_name ?? ""}`
                    : "Запущен локально (Mac)"
                  : botRuntime?.state === "error"
                    ? "Ошибка запуска"
                    : "Остановлен"}
              </Badge>
            </div>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">
              Выдача подписки и QR-кода, статус и трафик, заявки на продление.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="ghost" size="sm" disabled={busy !== null} onClick={() => void handleLoadBotLogs()}>
              <Terminal className="h-3.5 w-3.5" />
              Логи
            </Button>
            {botRuntime?.state === "running" && (
              <Button
                variant="danger"
                size="sm"
                disabled={busy !== null}
                onClick={() =>
                  setConfirmAction({
                    title: "Остановить Telegram-бота?",
                    description:
                      "Бот перестанет отвечать пользователям и принимать заявки на продление до следующего запуска.",
                    confirmLabel: "Остановить бота",
                    danger: true,
                    run: handleStopBot,
                  })
                }
              >
                <Square className="h-3.5 w-3.5" />
                {busy === "bot-stop" ? "Останавливаю..." : "Остановить"}
              </Button>
            )}
            <Button
              variant="primary"
              size="md"
              disabled={
                busy !== null ||
                (!botTokenInput.trim() && !botRuntime?.bot_token_configured) ||
                (botMode === "vps" && !botServerId && servers.length === 0)
              }
              onClick={() => void handleStartBot()}
            >
              <Play className="h-4 w-4" />
              {busy === "bot-start"
                ? botMode === "vps"
                  ? "Деплою на VPS..."
                  : "Запускаю..."
                : botRuntime?.state === "running"
                  ? "Перезапустить бота"
                  : "Подключить и запустить"}
            </Button>
          </div>
        </div>

        {botRuntime?.last_error && (
          <div className="rounded-[var(--radius-md)] border border-[var(--err-border)] bg-[var(--err-soft)] px-3.5 py-2.5 text-xs text-[var(--err)]">
            {botRuntime.last_error}
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <button
            type="button"
            onClick={() => setBotMode("local")}
            className={`flex items-start gap-3 rounded-[var(--radius-md)] border p-3.5 text-left transition-colors ${
              botMode === "local"
                ? "border-[var(--accent-border)] bg-[var(--accent-soft)]"
                : "border-[var(--border)] bg-[var(--bg)] hover:border-[var(--border-strong)]"
            }`}
          >
            <Laptop className={`mt-0.5 h-5 w-5 shrink-0 ${botMode === "local" ? "text-[var(--accent)]" : "text-[var(--text-muted)]"}`} />
            <div>
              <div className="text-sm font-semibold text-[var(--text)]">Локально на Mac</div>
              <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                Запуск процессом рядом с GutPanel. Работает, пока включён Mac.
              </p>
            </div>
          </button>
          <button
            type="button"
            onClick={() => setBotMode("vps")}
            className={`flex items-start gap-3 rounded-[var(--radius-md)] border p-3.5 text-left transition-colors ${
              botMode === "vps"
                ? "border-[var(--accent-border)] bg-[var(--accent-soft)]"
                : "border-[var(--border)] bg-[var(--bg)] hover:border-[var(--border-strong)]"
            }`}
          >
            <Server className={`mt-0.5 h-5 w-5 shrink-0 ${botMode === "vps" ? "text-[var(--accent)]" : "text-[var(--text-muted)]"}`} />
            <div>
              <div className="text-sm font-semibold text-[var(--text)]">На выбранном VPS</div>
              <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                Контейнер на VPS ходит в панель по закрытому обратному SSH-туннелю.
              </p>
            </div>
          </button>
        </div>

        {showVpsIndicators && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] px-3 py-2.5">
              <div className="text-xs text-[var(--text-muted)]">Контейнер</div>
              <Badge tone={indicatorTone(botRuntime?.container_running)} dot className="mt-1">
                {indicatorText(botRuntime?.container_running ?? null, "запущен", "не запущен")}
              </Badge>
              {botRuntime?.container_detail && (
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">{botRuntime.container_detail}</p>
              )}
            </div>
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] px-3 py-2.5">
              <div className="text-xs text-[var(--text-muted)]">Обратный туннель</div>
              <Badge
                tone={indicatorTone(botRuntime ? botRuntime.reverse_tunnel_active : null)}
                dot
                className="mt-1"
              >
                {indicatorText(botRuntime ? botRuntime.reverse_tunnel_active : null, "открыт", "закрыт")}
              </Badge>
            </div>
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] px-3 py-2.5">
              <div className="text-xs text-[var(--text-muted)]">Bot API</div>
              <Badge
                tone={indicatorTone(botRuntime ? Boolean(botRuntime.bot_api_ready) : null)}
                dot
                className="mt-1"
              >
                {indicatorText(botRuntime ? Boolean(botRuntime.bot_api_ready) : null, "доступен", "недоступен")}
              </Badge>
            </div>
          </div>
        )}

        {botMode === "vps" && (
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Сервер для размещения бота
            </label>
            <select
              value={botServerId}
              onChange={(e) => setBotServerId(e.target.value)}
              className={INPUT_CLASS}
            >
              {servers.length === 0 && <option value="">Нет серверов</option>}
              {servers.map((srv) => (
                <option key={srv.id} value={srv.id}>
                  {srv.name} (ssh {srv.ssh_alias}
                  {srv.domain ? ` · ${srv.domain}` : ""})
                </option>
              ))}
            </select>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Telegram Bot Token (от @BotFather){" "}
              {botRuntime?.bot_token_configured && (
                <span className="font-mono text-[var(--accent)]">
                  · сохранён ({botRuntime.bot_token_preview})
                </span>
              )}
            </label>
            <input
              type="password"
              value={botTokenInput}
              onChange={(e) => setBotTokenInput(e.target.value)}
              placeholder={
                botRuntime?.bot_token_configured
                  ? "Оставьте пустым, чтобы использовать сохранённый"
                  : "1234567890:AAH..."
              }
              className={INPUT_CLASS}
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Admin Telegram ID (через запятую)
            </label>
            <input
              value={botAdminIds}
              onChange={(e) => setBotAdminIds(e.target.value)}
              placeholder="например: 123456789"
              className={INPUT_CLASS}
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Название сервиса (бренд в боте)
            </label>
            <input
              value={botBrand}
              onChange={(e) => setBotBrand(e.target.value)}
              placeholder="GutVPN"
              className={`${INPUT_CLASS} font-sans`}
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
              Контакт поддержки (опционально)
            </label>
            <input
              value={botSupport}
              onChange={(e) => setBotSupport(e.target.value)}
              placeholder="@your_support"
              className={`${INPUT_CLASS} font-sans`}
            />
          </div>
        </div>

        {botLogs !== null && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
              <span>Последние логи бота</span>
              <button type="button" onClick={() => setBotLogs(null)} className="hover:text-[var(--text)]">
                Скрыть
              </button>
            </div>
            <pre className="max-h-56 overflow-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] p-3 font-mono text-xs text-[var(--text-secondary)]">
              {botLogs.length > 0 ? botLogs.join("\n") : "Логов пока нет."}
            </pre>
          </div>
        )}
      </Card>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card padding="md" className="flex flex-col justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-base font-semibold text-[var(--text)]">
                <Bot className="h-4 w-4 text-[var(--accent)]" />
                Telegram-бот (<code className="font-mono text-sm">/api/bot/v1</code>)
              </div>
              <Badge tone={botInfo?.token_configured ? "ok" : "neutral"} dot>
                {botInfo?.token_configured ? "Bearer-токен активен" : "Без токена (localhost)"}
              </Badge>
            </div>
            <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
              Локальный REST-контракт для Telegram-бота: продление, ссылка по tg_id, список истекающих.
            </p>
            <div className="mt-4 space-y-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] p-3.5 text-sm">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[var(--text-muted)]">Base URL</span>
                <code className="font-mono text-xs text-[var(--text)]">
                  {botInfo?.base_url ?? "http://127.0.0.1:8797/api/bot/v1"}
                </code>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-[var(--text-muted)]">Клиентов с Telegram ID</span>
                <span className="font-mono-tabular font-medium text-[var(--text)]">
                  {botInfo ? `${botInfo.clients_with_tg} из ${botInfo.clients_total}` : "—"}
                </span>
              </div>
              {botInfo?.token_preview && (
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[var(--text-muted)]">Токен ({botInfo.token_source})</span>
                  <code className="font-mono text-xs text-[var(--text-secondary)]">{botInfo.token_preview}</code>
                </div>
              )}
            </div>
            {revealedToken && (
              <div className="mt-3 rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] p-3.5 text-xs">
                <div className="font-medium text-[var(--warn)]">Сохраните новый токен (показывается один раз):</div>
                <div className="mt-2 flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate rounded-[var(--radius-sm)] bg-[var(--bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--text)]">
                    {revealedToken}
                  </code>
                  <Button variant="primary" size="sm" onClick={() => void copyText("bot-token", revealedToken)}>
                    {copiedCmd === "bot-token" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                    Копировать
                  </Button>
                </div>
              </div>
            )}
          </div>
          <div className="flex flex-wrap gap-2 border-t border-[var(--border)] pt-3">
            <Button
              variant="primary"
              size="sm"
              disabled={busy !== null}
              onClick={() => {
                if (botInfo?.token_configured) {
                  setConfirmAction({
                    title: "Перевыпустить Bearer-токен Bot API?",
                    description:
                      "Старый токен немедленно перестанет действовать. Если бот работает со старым токеном, его потребуется перезапустить.",
                    confirmLabel: "Перевыпустить токен",
                    danger: true,
                    run: handleRotateBotToken,
                  });
                } else {
                  void handleRotateBotToken();
                }
              }}
            >
              <KeyRound className="h-3.5 w-3.5" />
              {botInfo?.token_configured ? "Перевыпустить токен" : "Создать Bearer-токен"}
            </Button>
            {botInfo?.token_configured && botInfo.token_source === "db" && (
              <Button
                variant="danger"
                size="sm"
                disabled={busy !== null}
                onClick={() =>
                  setConfirmAction({
                    title: "Сбросить Bearer-токен Bot API?",
                    description:
                      "Текущий токен будет удалён из базы панели. Запросы бота по /api/bot/v1 перестанут авторизоваться до создания нового токена.",
                    confirmLabel: "Сбросить токен",
                    danger: true,
                    run: handleDisableBotToken,
                  })
                }
              >
                Сбросить токен
              </Button>
            )}
          </div>
        </Card>

        <Card padding="md" className="flex flex-col justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-base font-semibold text-[var(--text)]">
                <Laptop className="h-4 w-4 text-[var(--accent)]" />
                Автозапуск на Mac (<code className="font-mono text-sm">launchd</code>)
              </div>
              <Badge tone={botInfo?.launchd_installed ? "ok" : "neutral"} dot>
                {botInfo?.launchd_installed ? "Установлен" : "Не установлен"}
              </Badge>
            </div>
            <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
              Запускает GutPanel в фоне при входе в macOS одним процессом на{" "}
              <code className="font-mono text-xs">http://127.0.0.1:8797/</code>.
            </p>
            <div className="mt-4 space-y-2.5">
              <div className="flex items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5">
                <code className="truncate font-mono text-xs text-[var(--text)]">./scripts/install-launchd.sh</code>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void copyText("launchd-in", "./scripts/install-launchd.sh")}
                >
                  {copiedCmd === "launchd-in" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  Установить
                </Button>
              </div>
              <div className="flex items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5">
                <code className="truncate font-mono text-xs text-[var(--text)]">./scripts/uninstall-launchd.sh</code>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void copyText("launchd-out", "./scripts/uninstall-launchd.sh")}
                >
                  {copiedCmd === "launchd-out" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  Удалить
                </Button>
              </div>
            </div>
          </div>
        </Card>
      </div>

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={confirmAction?.title ?? ""}
        description={confirmAction?.description ?? ""}
        confirmLabel={confirmAction?.confirmLabel ?? "Подтвердить"}
        danger={confirmAction?.danger ?? false}
        busy={busy !== null}
        onConfirm={() => {
          const action = confirmAction;
          setConfirmAction(null);
          if (action) void action.run();
        }}
        onCancel={() => setConfirmAction(null)}
      />
    </div>
  );
}
