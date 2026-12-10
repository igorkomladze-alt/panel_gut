import { useEffect, useState } from "react";
import { Pencil, X } from "lucide-react";
import { api } from "../api/client";
import { useDialogA11y } from "./ui";
import type { ServerItem, ServerUpdatePayload, SSHHostEntry } from "../types";

interface EditServerModalProps {
  server: ServerItem | null;
  open: boolean;
  onClose: () => void;
  onSubmit: (id: string, payload: ServerUpdatePayload) => Promise<void>;
}

export function EditServerModal({
  server,
  open,
  onClose,
  onSubmit,
}: EditServerModalProps) {
  const [aliases, setAliases] = useState<SSHHostEntry[]>([]);
  const [name, setName] = useState("");
  const [sshAlias, setSshAlias] = useState("");
  const [host, setHost] = useState("");
  const [domain, setDomain] = useState("");
  const [agentPort, setAgentPort] = useState("7777");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialogRef = useDialogA11y(open && Boolean(server), onClose, { disableEscape: submitting });

  useEffect(() => {
    if (!open || !server) return;
    setName(server.name);
    setSshAlias(server.ssh_alias);
    setHost(server.host);
    setDomain(server.domain);
    setAgentPort(String(server.agent_port || 7777));
    setNotes(server.notes || "");
    setError(null);
    api
      .sshAliases()
      .then(setAliases)
      .catch(() => setAliases([]));
  }, [open, server]);

  if (!open || !server) return null;

  const handleAliasPick = (alias: string) => {
    setSshAlias(alias);
    const found = aliases.find((a) => a.alias === alias);
    if (found?.hostname) {
      setHost(found.hostname);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await onSubmit(server.id, {
        name: name.trim(),
        ssh_alias: sshAlias.trim(),
        host: host.trim(),
        domain: domain.trim(),
        agent_port: Number(agentPort) || 7777,
        notes: notes.trim(),
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось обновить сервер");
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
      aria-label="Редактировать VPS"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs outline-none"
    >
      <div className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-6 shadow-xl dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-base font-semibold text-zinc-900 dark:text-zinc-100">
            <Pencil className="h-4 w-4" />
            Редактировать VPS / Смена IP
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="rounded-lg p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
          При смене IP, SSH-алиаса или домена все клиенты, UUID и ссылки подписок сохраняются —
          подписки перепубликуются автоматически.
        </p>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-3.5">
          {aliases.length > 0 && (
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                Подставить из `~/.ssh/config`
              </label>
              <select
                value={aliases.some((a) => a.alias === sshAlias) ? sshAlias : ""}
                onChange={(e) => {
                  if (e.target.value) handleAliasPick(e.target.value);
                }}
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              >
                <option value="">— Оставить текущий / ввести вручную —</option>
                {aliases.map((a) => (
                  <option key={a.alias} value={a.alias} disabled={Boolean(a.blocked)}>
                    {a.blocked ? "⛔ " : ""}
                    {a.alias} {a.hostname ? `(${a.hostname})` : ""}
                    {a.blocked ? " [боевой, заблокирован]" : ""}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
              Название в панели *
            </label>
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                SSH-алиас *
              </label>
              <input
                required
                value={sshAlias}
                onChange={(e) => setSshAlias(e.target.value)}
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                Порт агента
              </label>
              <input
                type="number"
                min={1}
                max={65535}
                value={agentPort}
                onChange={(e) => setAgentPort(e.target.value)}
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                Публичный IPv4
              </label>
              <input
                value={host}
                onChange={(e) => setHost(e.target.value)}
                placeholder="203.0.113.10"
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
                Домен
              </label>
              <input
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
                placeholder="sub.example.com"
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-zinc-700 dark:text-zinc-300">
              Заметка
            </label>
            <input
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </div>

          {error && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-400">
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-zinc-300 px-4 py-2 text-xs font-medium text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              Отмена
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-lg bg-zinc-900 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
            >
              {submitting ? "Сохраняю..." : "Сохранить"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
