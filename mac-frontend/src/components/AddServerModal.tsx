import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { api } from "../api/client";
import { useDialogA11y } from "./ui";
import type { ServerCreatePayload, SSHHostEntry } from "../types";

interface AddServerModalProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (payload: ServerCreatePayload, openBootstrap: boolean) => Promise<void>;
}

export function AddServerModal({ open, onClose, onSubmit }: AddServerModalProps) {
  const [aliases, setAliases] = useState<SSHHostEntry[]>([]);
  const [name, setName] = useState("");
  const [sshAlias, setSshAlias] = useState("");
  const [host, setHost] = useState("");
  const [domain, setDomain] = useState("");
  const [countryCode, setCountryCode] = useState("");
  const [countryFlag, setCountryFlag] = useState("");
  const [countryName, setCountryName] = useState("");
  const [detectingGeo, setDetectingGeo] = useState(false);
  const [notes, setNotes] = useState("");
  const [openBootstrap, setOpenBootstrap] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialogRef = useDialogA11y(open, onClose, { disableEscape: submitting });

  useEffect(() => {
    if (!open) return;
    api
      .sshAliases()
      .then(setAliases)
      .catch(() => setAliases([]));
  }, [open]);

  if (!open) return null;

  const detectCountryForHost = async (targetHost: string, fallbackAlias?: string) => {
    const cleaned = targetHost.trim();
    if (!cleaned) return;
    setDetectingGeo(true);
    try {
      const geo = await api.geoipLookup(cleaned);
      if (geo.flag && geo.country_code) {
        setCountryCode(geo.country_code);
        setCountryFlag(geo.flag);
        setCountryName(geo.country_name || geo.country_code);
        setName((prev) => {
          const trimmed = prev.trim();
          const hasFlag = /[\u{1F1E6}-\u{1F1FF}]/u.test(trimmed);
          if (!trimmed || (fallbackAlias && trimmed === fallbackAlias)) {
            return `${geo.flag} ${geo.country_name || geo.country_code}`;
          }
          if (!hasFlag) {
            return `${geo.flag} ${trimmed}`;
          }
          return prev;
        });
      }
    } catch {
      // ignore geoip failures
    } finally {
      setDetectingGeo(false);
    }
  };

  const handleAliasPick = (alias: string) => {
    const found = aliases.find((a) => a.alias === alias);
    if (found?.blocked) {
      setError(found.blocked_reason || "Этот алиас защищён от изменений.");
      return;
    }
    setError(null);
    setSshAlias(alias);
    if (found) {
      if (!name) setName(found.alias);
      if (found.hostname) {
        setHost(found.hostname);
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await onSubmit(
        {
          name: name.trim(),
          ssh_alias: sshAlias.trim(),
          host: host.trim(),
          domain: domain.trim(),
          country_code: countryCode,
          country_flag: countryFlag,
          notes: notes.trim(),
        },
        openBootstrap
      );
      setName("");
      setSshAlias("");
      setHost("");
      setDomain("");
      setCountryCode("");
      setCountryFlag("");
      setCountryName("");
      setNotes("");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось добавить сервер");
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
      aria-label="Добавить VPS"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs outline-none"
    >
      <div className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-6 shadow-xl dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            Добавить VPS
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
          Подключение идёт через системный <code className="font-mono">~/.ssh/config</code> и локальный SSH-туннель к <code className="font-mono">127.0.0.1:7777</code>.
        </p>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3.5">
          {aliases.length > 0 && (
            <div>
              <label
                htmlFor="add-server-ssh-picker"
                className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
              >
                Выбрать из <code className="font-mono">~/.ssh/config</code>
              </label>
              <select
                id="add-server-ssh-picker"
                autoFocus
                value={sshAlias}
                onChange={(e) => handleAliasPick(e.target.value)}
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              >
                <option value="">— Ввести вручную —</option>
                {aliases.map((a) => (
                  <option key={a.alias} value={a.alias} disabled={Boolean(a.blocked)}>
                    {a.blocked ? "⛔ [боевой, заблокирован] " : ""}
                    {a.alias} {a.hostname ? `(${a.hostname})` : ""}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div>
            <label
              htmlFor="add-server-ssh-alias"
              className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
            >
              SSH-алиас *
            </label>
            <input
              id="add-server-ssh-alias"
              autoFocus={aliases.length === 0}
              required
              value={sshAlias}
              onChange={(e) => setSshAlias(e.target.value)}
              placeholder="например: vps-eu-1"
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </div>

          <div>
            <div className="flex items-center justify-between">
              <label
                htmlFor="add-server-name"
                className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
              >
                Название в панели *
              </label>
              {detectingGeo ? (
                <span className="text-[11px] text-zinc-400">Определяю страну...</span>
              ) : countryFlag && countryCode ? (
                <span className="rounded bg-zinc-100 px-1.5 py-0.5 text-[11px] text-zinc-700 dark:bg-zinc-800 dark:text-zinc-200">
                  {countryFlag} {countryName} ({countryCode})
                </span>
              ) : null}
            </div>
            <input
              id="add-server-name"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="🇫🇮 Finland"
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="add-server-host"
                className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
              >
                Публичный IPv4
              </label>
              <input
                id="add-server-host"
                value={host}
                onChange={(e) => setHost(e.target.value)}
                onBlur={() => void detectCountryForHost(host, sshAlias)}
                placeholder="203.0.113.10"
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
            <div>
              <label
                htmlFor="add-server-domain"
                className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
              >
                Домен
              </label>
              <input
                id="add-server-domain"
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
                placeholder="sub.example.com"
                className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="add-server-notes"
              className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
            >
              Заметка
            </label>
            <input
              id="add-server-notes"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Ubuntu 24.04 KVM"
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </div>

          <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs text-zinc-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
            <input
              type="checkbox"
              checked={openBootstrap}
              onChange={(e) => setOpenBootstrap(e.target.checked)}
              className="rounded"
            />
            Сразу открыть мастер авто-настройки нового VPS (Docker, агент, BBR, стек)
          </label>

          {error && (
            <div
              role="alert"
              className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-400"
            >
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
              {submitting ? "Сохраняю..." : "Добавить сервер"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
