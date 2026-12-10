import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  Archive,
  GitBranch,
  KeyRound,
  Moon,
  Plug,
  PlugZap,
  Plus,
  Route,
  Search,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Wand2,
} from "lucide-react";
import type { ServerItem } from "../types";
import type { PageTab } from "./Sidebar";

interface CommandItem {
  id: string;
  group: "Навигация" | "Серверы" | "Действия";
  label: string;
  hint?: string;
  keywords: string;
  icon: typeof Activity;
  dotTone?: "accent" | "warn" | "err" | "neutral";
  onSelect: () => void;
}

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  servers: ServerItem[];
  selectedServer: ServerItem | null;
  darkMode: boolean;
  advancedMode: boolean;
  onSelectTab: (tab: PageTab) => void;
  onSelectServer: (id: string) => void;
  onOpenAddServer: () => void;
  onOpenBootstrap: () => void;
  onToggleTunnel: () => void;
  onToggleDark: () => void;
  onToggleAdvanced: () => void;
}

const DOT_CLASS = {
  accent: "bg-[var(--accent)]",
  warn: "bg-[var(--warn)]",
  err: "bg-[var(--err)]",
  neutral: "bg-[var(--text-muted)]/50",
};

export function CommandPalette({
  open,
  onClose,
  servers,
  selectedServer,
  darkMode,
  advancedMode,
  onSelectTab,
  onSelectServer,
  onOpenAddServer,
  onOpenBootstrap,
  onToggleTunnel,
  onToggleDark,
  onToggleAdvanced,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIndex(0);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [open]);

  const items = useMemo<CommandItem[]>(() => {
    const run = (fn: () => void) => () => {
      onClose();
      fn();
    };

    const nav: CommandItem[] = [
      {
        id: "tab:dashboard",
        group: "Навигация",
        label: "Обзор",
        hint: "Метрики, сервисы и статус VPS",
        keywords: "dashboard обзор главная метрики",
        icon: Activity,
        onSelect: run(() => onSelectTab("dashboard")),
      },
      {
        id: "tab:accesses",
        group: "Навигация",
        label: "Клиенты и доступы",
        hint: "Подписки, QR, лимиты",
        keywords: "клиенты доступы users qr xkeen",
        icon: KeyRound,
        onSelect: run(() => onSelectTab("accesses")),
      },
      {
        id: "tab:routing",
        group: "Навигация",
        label: "Маршрутизация / РКН",
        hint: "Правила трафика и гео-списки",
        keywords: "маршрутизация routing ркн geoip",
        icon: Route,
        onSelect: run(() => onSelectTab("routing")),
      },
      {
        id: "tab:cascade",
        group: "Навигация",
        label: "Каскад (Цепочки)",
        hint: "Цепочки серверов",
        keywords: "каскад cascade цепочки bridge",
        icon: GitBranch,
        onSelect: run(() => onSelectTab("cascade")),
      },
      {
        id: "tab:backups",
        group: "Навигация",
        label: "Инструменты и бэкапы",
        hint: "Бэкапы, BBR и SNI",
        keywords: "бэкапы инструменты bbr sni",
        icon: Archive,
        onSelect: run(() => onSelectTab("backups")),
      },
      {
        id: "tab:integrations",
        group: "Навигация",
        label: "Интеграции",
        hint: "Telegram-бот и автозапуск Mac",
        keywords: "интеграции telegram бот launchd mac",
        icon: Plug,
        onSelect: run(() => onSelectTab("integrations")),
      },
      {
        id: "tab:diagnostics",
        group: "Навигация",
        label: "Диагностика",
        hint: "Здоровье флота и watchdog",
        keywords: "диагностика diagnostics health watchdog",
        icon: ShieldCheck,
        onSelect: run(() => onSelectTab("diagnostics")),
      },
    ];

    const srvItems: CommandItem[] = servers.map((srv) => {
      const st = srv.tunnel?.state;
      const dotTone: CommandItem["dotTone"] =
        st === "connected"
          ? "accent"
          : st === "connecting"
            ? "warn"
            : st === "error"
              ? "err"
              : "neutral";
      return {
        id: `srv:${srv.id}`,
        group: "Серверы",
        label: srv.name,
        hint: `ssh ${srv.ssh_alias}${srv.domain ? ` · ${srv.domain}` : ""}`,
        keywords: `${srv.name} ${srv.ssh_alias} ${srv.domain ?? ""} ${srv.host ?? ""}`,
        icon: Server,
        dotTone,
        onSelect: run(() => onSelectServer(srv.id)),
      };
    });

    const isConnected = selectedServer?.tunnel?.state === "connected";
    const actions: CommandItem[] = [
      ...(selectedServer
        ? [
            {
              id: "act:tunnel",
              group: "Действия" as const,
              label: isConnected
                ? `Отключить туннель (${selectedServer.name})`
                : `Подключиться к ${selectedServer.name}`,
              hint: `ssh ${selectedServer.ssh_alias}`,
              keywords: "подключиться отключить туннель tunnel connect disconnect",
              icon: isConnected ? Plug : PlugZap,
              onSelect: run(onToggleTunnel),
            },
            {
              id: "act:bootstrap",
              group: "Действия" as const,
              label: `Авто-настройка VPS (${selectedServer.name})`,
              hint: "Установить/обновить агент и стек",
              keywords: "авто-настройка bootstrap установка",
              icon: Wand2,
              onSelect: run(onOpenBootstrap),
            },
          ]
        : []),
      {
        id: "act:add-server",
        group: "Действия",
        label: "Добавить новый VPS",
        hint: "Из ~/.ssh/config",
        keywords: "добавить сервер vps add",
        icon: Plus,
        onSelect: run(onOpenAddServer),
      },
      {
        id: "act:theme",
        group: "Действия",
        label: darkMode ? "Переключить на светлую тему" : "Переключить на тёмную тему",
        keywords: "тема theme dark light светлая тёмная",
        icon: darkMode ? Sun : Moon,
        onSelect: run(onToggleDark),
      },
      {
        id: "act:mode",
        group: "Действия",
        label: advancedMode
          ? "Переключить режим на Lite"
          : "Переключить режим на Advanced",
        keywords: "режим advanced lite",
        icon: SlidersHorizontal,
        onSelect: run(onToggleAdvanced),
      },
    ];

    return [...srvItems, ...nav, ...actions];
  }, [
    servers,
    selectedServer,
    darkMode,
    advancedMode,
    onClose,
    onSelectTab,
    onSelectServer,
    onOpenAddServer,
    onOpenBootstrap,
    onToggleTunnel,
    onToggleDark,
    onToggleAdvanced,
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (i) =>
        i.label.toLowerCase().includes(q) ||
        (i.hint?.toLowerCase().includes(q) ?? false) ||
        i.keywords.toLowerCase().includes(q)
    );
  }, [items, query]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setActiveIndex((i) => (filtered.length > 0 ? (i + 1) % filtered.length : 0));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActiveIndex((i) =>
          filtered.length > 0 ? (i - 1 + filtered.length) % filtered.length : 0
        );
      } else if (e.key === "Enter") {
        e.preventDefault();
        filtered[activeIndex]?.onSelect();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, filtered, activeIndex, onClose]);

  if (!open) return null;

  const groups: Array<CommandItem["group"]> = ["Серверы", "Навигация", "Действия"];
  let runningIdx = -1;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Палитра команд"
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 px-4 pt-[14vh] backdrop-blur-xs"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-xl overflow-hidden rounded-[var(--radius-lg)] border border-[var(--border-strong)] bg-[var(--surface-elevated)] shadow-[var(--shadow-popover)]">
        <div className="flex items-center gap-3 border-b border-[var(--border)] px-4 py-3">
          <Search className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Поиск серверов, вкладок и действий..."
            className="w-full bg-transparent text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <kbd className="rounded border border-[var(--border-strong)] bg-[var(--bg)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--text-muted)]">
            ESC
          </kbd>
        </div>

        <div className="max-h-96 overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-sm text-[var(--text-muted)]">
              Ничего не найдено по запросу «{query}».
            </div>
          ) : (
            groups.map((groupName) => {
              const groupItems = filtered.filter((i) => i.group === groupName);
              if (groupItems.length === 0) return null;
              return (
                <div key={groupName} className="mb-2 last:mb-0">
                  <div className="px-2.5 py-1.5 text-[11px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
                    {groupName}
                  </div>
                  {groupItems.map((item) => {
                    runningIdx += 1;
                    const idx = runningIdx;
                    const active = idx === activeIndex;
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onMouseEnter={() => setActiveIndex(idx)}
                        onClick={item.onSelect}
                        className={`flex w-full items-center justify-between gap-3 rounded-[var(--radius-sm)] px-3 py-2 text-left text-sm transition-colors ${
                          active
                            ? "bg-[var(--accent-soft)] text-[var(--text)]"
                            : "text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
                        }`}
                      >
                        <span className="flex min-w-0 items-center gap-2.5">
                          {item.dotTone ? (
                            <span
                              className={`h-2 w-2 shrink-0 rounded-full ${DOT_CLASS[item.dotTone]}`}
                            />
                          ) : (
                            <Icon
                              className={`h-4 w-4 shrink-0 ${
                                active ? "text-[var(--accent)]" : "text-[var(--text-muted)]"
                              }`}
                            />
                          )}
                          <span className="truncate font-medium text-[var(--text)]">
                            {item.label}
                          </span>
                        </span>
                        {item.hint && (
                          <span className="font-mono-tabular shrink-0 truncate text-xs text-[var(--text-muted)]">
                            {item.hint}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border)] bg-[var(--bg)]/50 px-4 py-2 text-[11px] text-[var(--text-muted)]">
          <span>↑↓ выбор · Enter выполнить · Esc закрыть</span>
          <span className="font-mono">⌘K</span>
        </div>
      </div>
    </div>
  );
}
