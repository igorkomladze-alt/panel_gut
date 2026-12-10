import { useCallback, useEffect, useState } from "react";
import {
  Archive,
  Download,
  Gauge,
  Radio,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  PageHeader,
  useToast,
} from "../components/ui";
import type { BackupItem, BbrStatus, ServerItem, SniProbeResult } from "../types";

interface BackupsPageProps {
  server: ServerItem | null;
}

type ToolSection = "backups" | "network";

const INPUT_CLASS =
  "h-10 w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] px-3 font-mono text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] transition-colors focus:border-[var(--accent)]";

export function BackupsPage({ server }: BackupsPageProps) {
  const toast = useToast();
  const [section, setSection] = useState<ToolSection>("backups");
  const [backups, setBackups] = useState<BackupItem[]>([]);
  const [unattached, setUnattached] = useState<BackupItem[]>([]);
  const [bbr, setBbr] = useState<BbrStatus | null>(null);
  const [sniResults, setSniResults] = useState<SniProbeResult[]>([]);
  const [extraDomains, setExtraDomains] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [confirmState, setConfirmState] = useState<{
    kind: "restore" | "delete";
    backup: BackupItem;
  } | null>(null);
  const [confirmAction, setConfirmAction] = useState<{
    title: string;
    description: string;
    confirmLabel: string;
    danger?: boolean;
    run: () => Promise<void>;
  } | null>(null);

  const isConnected = server?.tunnel?.state === "connected";

  const loadData = useCallback(async () => {
    if (!server) {
      setBackups([]);
      setUnattached([]);
      setBbr(null);
      return;
    }
    try {
      const [list, loose] = await Promise.all([
        api.listServerBackups(server.id),
        api.listUnattachedBackups(),
      ]);
      setBackups(list);
      setUnattached(loose);
      if (server.tunnel?.state === "connected") {
        const bbrStatus = await api.getServerBbr(server.id);
        setBbr(bbrStatus);
      } else {
        setBbr(null);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка загрузки инструментов");
    }
  }, [server]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (!server) {
    return (
      <EmptyState
        icon={<Archive className="h-5 w-5" />}
        title="Сервер не выбран"
        description="Выберите сервер в сайдбаре для управления бэкапами, BBR, подбором SNI и интеграцией Telegram-бота."
      />
    );
  }

  const handleAttachBackup = async (backup: BackupItem) => {
    setBusy(`attach:${backup.id}`);
    setError(null);
    try {
      await api.attachServerBackup(server.id, backup.id);
      toast.ok(`Архив ${backup.filename} подключён к «${server.name}»`);
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось подключить архив";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleCreateBackup = async () => {
    setBusy("backup");
    setError(null);
    try {
      const created = await api.createServerBackup(server.id);
      toast.ok(
        `Бэкап сохранён на Mac: ${created.filename} (${formatBytes(created.size_bytes)})`
      );
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось создать бэкап";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleConfirmBackupAction = async () => {
    if (!confirmState) return;
    const { kind, backup } = confirmState;
    setBusy(`${kind}:${backup.id}`);
    setError(null);
    try {
      if (kind === "restore") {
        const res = await api.restoreServerBackup(server.id, backup.id);
        toast.ok(
          `Восстановлено файлов на VPS: ${res.restored_files} из ${backup.filename}`
        );
      } else {
        await api.deleteServerBackup(server.id, backup.id);
        toast.info(`Архив «${backup.filename}» удалён.`);
        await loadData();
      }
      setConfirmState(null);
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : kind === "restore"
            ? "Ошибка восстановления бэкапа"
            : "Ошибка удаления";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleToggleBbr = async () => {
    setBusy("bbr");
    setError(null);
    try {
      if (bbr?.enabled) {
        const res = await api.disableServerBbr(server.id);
        setBbr(res);
        toast.info(`TCP BBR выключен: ${res.current} (${res.default_qdisc})`);
      } else {
        const res = await api.enableServerBbr(server.id);
        setBbr(res);
        toast.ok(`TCP BBR включён: ${res.current} (${res.default_qdisc})`);
      }
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : bbr?.enabled
            ? "Ошибка выключения BBR"
            : "Ошибка включения BBR";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleScanSni = async () => {
    setBusy("sni");
    setError(null);
    try {
      const extras = extraDomains
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await api.scanServerSni(server.id, extras);
      setSniResults(res);
      toast.ok(`Проверено SNI-кандидатов: ${res.length}`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Ошибка сканирования SNI";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };

  const handleApplySni = async (domain: string) => {
    setBusy(`apply-sni:${domain}`);
    setError(null);
    try {
      await api.applyServerSni(server.id, domain);
      toast.ok(
        `REALITY SNI обновлён на ${domain}, стек перезапущен, подписки обновлены.`
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Не удалось применить SNI";
      setError(msg);
      toast.err(msg);
    } finally {
      setBusy(null);
    }
  };


  const tabs: Array<{
    id: ToolSection;
    label: string;
    icon: typeof Archive;
    count?: number;
  }> = [
    { id: "backups", label: "Бэкапы", icon: Archive, count: backups.length },
    { id: "network", label: "Сеть и SNI (BBR / REALITY)", icon: Radio },
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Инструменты и бэкапы"
        meta={`Снимки /opt/vpspanel/data на Mac, TCP BBR и подбор REALITY SNI · ${server.name}`}
        actions={
          section === "backups" ? (
            <Button
              variant="primary"
              disabled={!isConnected || busy !== null}
              onClick={() => void handleCreateBackup()}
            >
              <Download className="h-4 w-4" />
              {busy === "backup" ? "Сохраняю..." : "Создать бэкап"}
            </Button>
          ) : undefined
        }
      />

      <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--border)] pb-3">
        {tabs.map(({ id, label, icon: Icon, count }) => {
          const active = section === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => setSection(id)}
              className={`inline-flex items-center gap-2 rounded-[var(--radius-md)] border px-3.5 py-2 text-sm font-medium transition-colors ${
                active
                  ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "border-transparent text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
              }`}
            >
              <Icon className="h-4 w-4" />
              {label}
              {count !== undefined && (
                <span className="font-mono-tabular rounded-full bg-[var(--surface-elevated)] px-1.5 py-0.5 text-xs text-[var(--text-muted)]">
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>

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

      {/* Секция 1: Бэкапы */}
      {section === "backups" && (
        <Card padding="md">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-[var(--text)]">
                Архивы <code className="font-mono text-sm">/opt/vpspanel/data</code> на Mac
              </h2>
              <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                Хранятся локально на Mac. При восстановлении заменяют конфиги и
                сертификаты на VPS и перезапускают стек.
              </p>
            </div>
            {!isConnected && (
              <Badge tone="warn" dot>
                Подключите туннель для создания/восстановления
              </Badge>
            )}
          </div>

          <div className="mt-4">
            {backups.length === 0 ? (
              <EmptyState
                icon={<Archive className="h-5 w-5" />}
                title="Бэкапов пока нет"
                description={
                  isConnected
                    ? "Нажмите «Создать бэкап», чтобы скачать снимок конфигов, ключей и сертификатов с VPS на Mac."
                    : "Сначала подключите SSH-туннель к серверу в верхней панели, чтобы скачать первый снимок конфигов и ключей с VPS на Mac."
                }
                action={
                  isConnected ? (
                    <Button
                      variant="primary"
                      disabled={busy !== null}
                      onClick={() => void handleCreateBackup()}
                    >
                      <Download className="h-4 w-4" />
                      Создать первый бэкап
                    </Button>
                  ) : undefined
                }
              />
            ) : (
              <div className="divide-y divide-[var(--border)] rounded-[var(--radius-md)] border border-[var(--border)]">
                {backups.map((b) => (
                  <div
                    key={b.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-[var(--surface-hover)]/45"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-mono text-sm font-medium text-[var(--text)]">
                        {b.filename}
                      </div>
                      <div className="font-mono-tabular mt-0.5 text-xs text-[var(--text-muted)]">
                        {formatBytes(b.size_bytes)} ·{" "}
                        {new Date(b.created_at).toLocaleString("ru-RU")}
                        {b.content_sha256 ? ` · sha256 ${b.content_sha256.slice(0, 12)}` : ""}
                        {b.verify_error ? ` · ${b.verify_error}` : ""}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={!isConnected || busy !== null}
                        onClick={() =>
                          setConfirmState({ kind: "restore", backup: b })
                        }
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        Восстановить
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        disabled={busy !== null}
                        onClick={() =>
                          setConfirmState({ kind: "delete", backup: b })
                        }
                        title="Удалить архив с диска"
                        aria-label={`Удалить бэкап ${b.filename}`}
                        className="h-8.5 w-8.5 text-[var(--text-muted)] hover:text-[var(--err)]"
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
          {unattached.length > 0 && (
            <div className="mt-4 rounded-[var(--radius-md)] border border-[var(--border)] px-4 py-3">
              <h3 className="text-sm font-medium text-[var(--text)]">Архивы без карточки сервера</h3>
              <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                Файлы остались после удаления карточки. Подключение проверяет sha256 и привязывает архив к выбранному серверу.
              </p>
              <div className="mt-3 space-y-2">
                {unattached.map((item) => (
                  <div key={item.id} className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate font-mono text-xs text-[var(--text)]">{item.filename}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {item.ssh_alias || item.server_id} · {formatBytes(item.size_bytes)}
                        {item.content_sha256 ? ` · sha256 ${item.content_sha256.slice(0, 12)}` : ""}
                      </div>
                    </div>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy !== null}
                      onClick={() => void handleAttachBackup(item)}
                    >
                      Подключить сюда
                    </Button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>
      )}

      {/* Секция 2: Сеть и SNI */}
      {section === "network" && (
        <div className="space-y-5">
          <Card padding="md">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <Gauge className="h-4 w-4 text-[var(--accent)]" />
                  <h2 className="text-base font-semibold text-[var(--text)]">
                    Ускорение TCP (BBR + fq)
                  </h2>
                  {bbr?.enabled && (
                    <Badge tone="ok" dot>
                      BBR активен
                    </Badge>
                  )}
                </div>
                <p className="mt-1 text-sm text-[var(--text-secondary)]">
                  Алгоритм BBR повышает скорость и стабильность VLESS REALITY при
                  потерях пакетов на мобильных сетях.
                </p>
              </div>
              <div className="flex items-center gap-3">
                <span className="font-mono-tabular text-sm text-[var(--text-muted)]">
                  {bbr ? `${bbr.current} (${bbr.default_qdisc})` : "туннель закрыт"}
                </span>
                <Button
                  variant={bbr?.enabled ? "secondary" : "primary"}
                  disabled={!isConnected || busy !== null}
                  onClick={() => void handleToggleBbr()}
                >
                  {busy === "bbr"
                    ? bbr?.enabled
                      ? "Выключаю..."
                      : "Включаю..."
                    : bbr?.enabled
                      ? "Выключить BBR"
                      : "Включить BBR"}
                </Button>
              </div>
            </div>
          </Card>

          <Card padding="md">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <Radio className="h-4 w-4 text-[var(--accent)]" />
                  <h2 className="text-base font-semibold text-[var(--text)]">
                    Подбор SNI под REALITY (TLS 1.3 + HTTP/2)
                  </h2>
                </div>
                <p className="mt-1 text-sm text-[var(--text-secondary)]">
                  Проверяет кандидаты на TLS 1.3 + ALPN h2 и измеряет реальную
                  задержку с{" "}
                  <span className="font-mono text-[var(--text)]">
                    {server.host || server.ssh_alias}
                  </span>
                  .
                </p>
              </div>
              <Button
                variant="primary"
                disabled={!isConnected || busy !== null}
                onClick={() => void handleScanSni()}
              >
                {busy === "sni" ? "Сканирую..." : "Сканировать SNI"}
              </Button>
            </div>

            <input
              value={extraDomains}
              onChange={(e) => setExtraDomains(e.target.value)}
              placeholder="Дополнительные домены через запятую (опционально, например: github.com, cloudflare.com)"
              className={`${INPUT_CLASS} mt-4`}
            />

            {sniResults.length > 0 && (
              <div className="mt-4 overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border)]">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-[var(--border)] bg-[var(--surface-elevated)]/40 text-xs font-medium text-[var(--text-muted)] uppercase">
                      <th className="px-4 py-2.5">Домен</th>
                      <th className="px-4 py-2.5">TLS / ALPN</th>
                      <th className="px-4 py-2.5">RTT</th>
                      <th className="px-4 py-2.5">Issuer</th>
                      <th className="px-4 py-2.5 text-right">Действие</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)]">
                    {sniResults.map((r) => (
                      <tr
                        key={r.domain}
                        className="hover:bg-[var(--surface-hover)]/45"
                      >
                        <td className="px-4 py-2.5 font-mono font-medium text-[var(--text)]">
                          {r.domain}
                        </td>
                        <td className="px-4 py-2.5">
                          {r.ok ? (
                            <Badge tone="ok">
                              {r.tls_version} · {r.alpn}
                            </Badge>
                          ) : (
                            <Badge tone="err">{r.error || "Не подходит"}</Badge>
                          )}
                        </td>
                        <td className="font-mono-tabular px-4 py-2.5 text-[var(--text)]">
                          {r.rtt_ms !== null ? `${r.rtt_ms} мс` : "—"}
                        </td>
                        <td className="max-w-xs truncate px-4 py-2.5 text-xs text-[var(--text-muted)]">
                          {r.issuer || "—"}
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          {r.ok && (
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busy !== null}
                              onClick={() =>
                                setConfirmAction({
                                  title: `Применить REALITY SNI «${r.domain}»?`,
                                  description: `Конфигурация Xray на сервере «${server.name}» будет обновлена, стек перезапущен, а подписки переизданы. Активные клиентские сессии кратковременно прервутся.`,
                                  confirmLabel: "Применить SNI",
                                  run: () => handleApplySni(r.domain),
                                })
                              }
                            >
                              {busy === `apply-sni:${r.domain}`
                                ? "Применяю..."
                                : "Применить SNI"}
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(confirmState)}
        title={
          confirmState?.kind === "restore"
            ? `Восстановить «${confirmState.backup.filename}»?`
            : `Удалить архив «${confirmState?.backup.filename ?? ""}»?`
        }
        description={
          confirmState?.kind === "restore"
            ? `Архив от ${new Date(confirmState.backup.created_at).toLocaleString("ru-RU")}, ${formatBytes(confirmState.backup.size_bytes)}${confirmState.backup.content_sha256 ? `, sha256 ${confirmState.backup.content_sha256.slice(0, 12)}` : ""}${confirmState.backup.verify_error ? `. Проверка: ${confirmState.backup.verify_error}` : ""}. Файлы на «${server.name}» будут заменены, стек перезапущен. Перед заменой агент сохраняет снимок и откатывает его, если сервисы не поднялись.`
            : "Архив бэкапа будет удалён с диска Mac без возможности восстановления."
        }
        confirmLabel={
          confirmState?.kind === "restore" ? "Восстановить" : "Удалить архив"
        }
        danger
        busy={busy !== null}
        onConfirm={() => void handleConfirmBackupAction()}
        onCancel={() => setConfirmState(null)}
      />

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={confirmAction?.title ?? ""}
        description={confirmAction?.description ?? ""}
        confirmLabel={confirmAction?.confirmLabel ?? "Подтвердить"}
        danger={confirmAction?.danger}
        busy={busy !== null}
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
