import { useEffect, useState } from "react";
import { AlertTriangle, Layers, ServerOff, Trash2, X } from "lucide-react";
import { api } from "../api/client";
import { useDialogA11y } from "./ui";
import type { ServerItem } from "../types";

export type DeleteServerMode = "panel_only" | "clean_stack" | "clean_vps";

interface DeleteServerModalProps {
  server: ServerItem | null;
  onClose: () => void;
  onConfirm: (serverId: string, mode: DeleteServerMode, deleteBackups: boolean) => Promise<void>;
}

const ROLE_LABELS: Record<string, string> = {
  entry: "вход",
  exit: "выход",
  backup: "запасной выход",
  service: "маршрут сервиса",
};

const MODE_OPTIONS: Array<{
  id: DeleteServerMode;
  title: string;
  description: string;
  danger?: boolean;
}> = [
  {
    id: "panel_only",
    title: "Просто удалить из панели",
    description:
      "Закрывает SSH-туннель, удаляет карточку сервера из панели и переопубликовывает подписки на оставшихся VPS. Сам VPS и локальные бэкапы не затрагиваются (если не отмечено ниже).",
  },
  {
    id: "clean_stack",
    title: "Очистить VPN-стек на VPS",
    description:
      "Останавливает и удаляет контейнеры VPN-стека (Gateway, Xray, Hysteria2, AmneziaWG, WARP, AdGuard) и правила port hopping, затем удаляет сервер из панели и обновляет подписки. Агент остаётся.",
  },
  {
    id: "clean_vps",
    title: "Очистить весь VPS (полное удаление GutPanel)",
    description:
      "Удаляет VPN-стек, контейнер и образы vpspanel-agent, каталог /opt/vpspanel и правила iptables port hopping (SSH, UFW и Docker не трогаются), затем удаляет сервер из панели и обновляет подписки.",
    danger: true,
  },
];

export function DeleteServerModal({ server, onClose, onConfirm }: DeleteServerModalProps) {
  const [mode, setMode] = useState<DeleteServerMode>("panel_only");
  const [deleteBackups, setDeleteBackups] = useState(false);
  const [backupCount, setBackupCount] = useState<number | null>(null);
  const [cascadeDeps, setCascadeDeps] = useState<
    Array<{ cascade_id: string; name: string; role: string; status: string }>
  >([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialogRef = useDialogA11y(Boolean(server), onClose, { disableEscape: submitting });

  useEffect(() => {
    if (!server) {
      setDeleteBackups(false);
      setBackupCount(null);
      setCascadeDeps([]);
      return;
    }
    let cancelled = false;
    setDeleteBackups(false);
    setBackupCount(null);
    setCascadeDeps([]);
    api
      .listServerBackups(server.id)
      .then((items) => {
        if (!cancelled) setBackupCount(items.length);
      })
      .catch(() => {
        if (!cancelled) setBackupCount(null);
      });
    api
      .listServerCascadeDependencies(server.id)
      .then((items) => {
        if (!cancelled) setCascadeDeps(items);
      })
      .catch(() => {
        if (!cancelled) setCascadeDeps([]);
      });
    return () => {
      cancelled = true;
    };
  }, [server]);

  if (!server) return null;

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      await onConfirm(server.id, mode, deleteBackups);
      setMode("panel_only");
      setDeleteBackups(false);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось запустить удаление сервера");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-labelledby="delete-server-modal-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs outline-none"
    >
      <div className="w-full max-w-lg rounded-2xl border border-zinc-200 bg-white p-5 shadow-2xl dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-rose-500/15 text-rose-600 dark:text-rose-400">
              <Trash2 className="h-4 w-4" />
            </div>
            <div>
              <h2
                id="delete-server-modal-title"
                className="text-base font-semibold text-zinc-900 dark:text-zinc-100"
              >
                Удаление сервера · {server.name}
              </h2>
              <p className="font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                {server.ssh_alias}
                {server.domain ? ` · ${server.domain}` : ""}
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            aria-label="Закрыть"
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {cascadeDeps.length > 0 && (
          <div className="mt-4 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-100">
            <p className="font-medium">Этот сервер входит в каскады</p>
            <ul className="mt-1 space-y-0.5">
              {cascadeDeps.map((item) => (
                <li key={item.cascade_id}>
                  {item.name}: {ROLE_LABELS[item.role] ?? item.role}
                  {item.status === "active" ? ", активен" : ""}
                </li>
              ))}
            </ul>
            <p className="mt-1 text-[11px]">
              Перед удалением карточки панель снимет цепочку. Если выходной узел не на связи, очистка останется в очереди.
            </p>
          </div>
        )}

        <div className="mt-4 space-y-2.5">
          {MODE_OPTIONS.map((opt) => {
            const selected = mode === opt.id;
            return (
              <label
                key={opt.id}
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition ${
                  selected
                    ? opt.danger
                      ? "border-rose-500/60 bg-rose-500/10"
                      : "border-zinc-900 bg-zinc-50 dark:border-zinc-100 dark:bg-zinc-900"
                    : "border-zinc-200 hover:bg-zinc-50 dark:border-zinc-800 dark:hover:bg-zinc-900/60"
                }`}
              >
                <input
                  type="radio"
                  name="deleteServerMode"
                  checked={selected}
                  onChange={() => setMode(opt.id)}
                  className="mt-1 h-4 w-4 accent-rose-600"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                    {opt.id === "panel_only" && <ServerOff className="h-3.5 w-3.5 text-zinc-500" />}
                    {opt.id === "clean_stack" && <Layers className="h-3.5 w-3.5 text-amber-500" />}
                    {opt.id === "clean_vps" && <AlertTriangle className="h-3.5 w-3.5 text-rose-500" />}
                    <span>{opt.title}</span>
                  </div>
                  <p className="mt-1 text-[11px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                    {opt.description}
                  </p>
                </div>
              </label>
            );
          })}
        </div>

        <label className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-xl border border-zinc-200 bg-zinc-50/70 p-3 text-xs dark:border-zinc-800 dark:bg-zinc-900/50">
          <input
            type="checkbox"
            checked={deleteBackups}
            onChange={(e) => setDeleteBackups(e.target.checked)}
            className="mt-0.5 h-4 w-4 accent-rose-600"
          />
          <div className="min-w-0">
            <div className="font-medium text-zinc-900 dark:text-zinc-100">
              Также удалить локальные архивы бэкапов на Mac
              {backupCount !== null ? ` (${backupCount} шт.)` : ""}
            </div>
            <p className="mt-0.5 text-[11px] text-zinc-500 dark:text-zinc-400">
              По умолчанию архивы сохраняются на диске Mac для возможного восстановления.
            </p>
          </div>
        </label>

        {error && (
          <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}

        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            Отмена
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => void handleSubmit()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-rose-500 disabled:opacity-50"
          >
            <Trash2 className="h-3.5 w-3.5" />
            {submitting ? "Запуск..." : "Удалить"}
          </button>
        </div>
      </div>
    </div>
  );
}
