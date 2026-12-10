import {
  Activity,
  Archive,
  GitBranch,
  KeyRound,
  Plug,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Route,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Trash2,
} from "lucide-react";
import type { ServerItem } from "../types";
import { Button } from "./ui";

export type PageTab =
  | "dashboard"
  | "accesses"
  | "routing"
  | "cascade"
  | "backups"
  | "integrations"
  | "diagnostics";

interface SidebarProps {
  servers: ServerItem[];
  selectedServerId: string | null;
  onSelectServer: (id: string) => void;
  onOpenAddServer: () => void;
  onDeleteServer: (id: string) => void;
  activeTab: PageTab;
  onSelectTab: (tab: PageTab) => void;
  darkMode: boolean;
  onToggleDark: () => void;
  advancedMode: boolean;
  onToggleAdvanced: () => void;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onOpenCommandPalette: () => void;
}

function statusDotClass(state?: string): string {
  switch (state) {
    case "connected":
      return "bg-[var(--accent)] shadow-[0_0_8px_var(--accent-border)]";
    case "connecting":
      return "bg-[var(--warn)] animate-pulse";
    case "error":
      return "bg-[var(--err)]";
    default:
      return "bg-[var(--text-muted)]/50";
  }
}

function GutPanelMark() {
  return (
    <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--radius-sm)] border border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]">
      <svg
        viewBox="0 0 20 20"
        fill="none"
        className="h-4 w-4"
        aria-hidden="true"
      >
        <path
          d="M10 2.5L16.5 6.25V13.75L10 17.5L3.5 13.75V6.25L10 2.5Z"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinejoin="round"
        />
        <circle cx="10" cy="10" r="2.2" fill="currentColor" />
      </svg>
    </span>
  );
}

export function Sidebar({
  servers,
  selectedServerId,
  onSelectServer,
  onOpenAddServer,
  onDeleteServer,
  activeTab,
  onSelectTab,
  darkMode,
  onToggleDark,
  advancedMode,
  onToggleAdvanced,
  collapsed,
  onToggleCollapsed,
  onOpenCommandPalette,
}: SidebarProps) {
  const navItems: { id: PageTab; label: string; icon: typeof Activity }[] = [
    { id: "dashboard", label: "Обзор", icon: Activity },
    { id: "accesses", label: "Клиенты и доступы", icon: KeyRound },
    { id: "routing", label: "Маршрутизация / РКН", icon: Route },
    { id: "cascade", label: "Каскад (Цепочки)", icon: GitBranch },
    { id: "backups", label: "Инструменты и бэкапы", icon: Archive },
    { id: "integrations", label: "Интеграции", icon: Plug },
    { id: "diagnostics", label: "Диагностика", icon: ShieldCheck },
  ];

  return (
    <aside
      className={`flex shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-sidebar)] transition-[width] duration-200 ${
        collapsed ? "w-[68px]" : "w-72"
      }`}
    >
      <div
        className={`flex items-center border-b border-[var(--border)] py-3.5 ${
          collapsed ? "justify-center px-2" : "justify-between px-4"
        }`}
      >
        {!collapsed && (
          <div className="min-w-0">
            <div className="flex items-center gap-2.5">
              <GutPanelMark />
              <div className="min-w-0">
                <div className="truncate text-[15px] font-semibold tracking-tight text-[var(--text)]">
                  GutPanel
                </div>
                <div className="font-mono-tabular text-[11px] leading-tight text-[var(--text-muted)]">
                  127.0.0.1 · Local
                </div>
              </div>
            </div>
          </div>
        )}

        <div className="flex items-center gap-1">
          {!collapsed && (
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleDark}
              title={darkMode ? "Светлая тема" : "Тёмная тема"}
              aria-label={darkMode ? "Включить светлую тему" : "Включить тёмную тему"}
              className="h-8 w-8"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapsed}
            title={collapsed ? "Развернуть сайдбар" : "Свернуть сайдбар"}
            aria-label={collapsed ? "Развернуть сайдбар" : "Свернуть сайдбар"}
            className="h-8 w-8"
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </Button>
        </div>
      </div>

      {/* Быстрый поиск ⌘K */}
      <div className="border-b border-[var(--border)] p-2.5">
        <button
          type="button"
          onClick={onOpenCommandPalette}
          title="Быстрый переход и команды (⌘K)"
          className={`flex w-full items-center rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg)] text-xs text-[var(--text-muted)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)] ${
            collapsed ? "justify-center p-2" : "justify-between px-2.5 py-1.5"
          }`}
        >
          <span className="flex items-center gap-2">
            <Search className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && <span>Поиск команд...</span>}
          </span>
          {!collapsed && (
            <kbd className="rounded border border-[var(--border-strong)] bg-[var(--surface)] px-1.5 py-0.5 font-mono text-[10px]">
              ⌘K
            </kbd>
          )}
        </button>
      </div>

      <nav
        aria-label="Основная навигация"
        className="space-y-0.5 border-b border-[var(--border)] p-2.5"
      >
        {navItems.map(({ id, label, icon: Icon }) => {
          const active = activeTab === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onSelectTab(id)}
              title={collapsed ? label : undefined}
              aria-current={active ? "page" : undefined}
              className={`relative flex w-full items-center rounded-[var(--radius-sm)] text-sm font-medium transition-colors duration-150 ${
                collapsed ? "justify-center p-2.5" : "gap-2.5 px-3 py-2.5"
              } ${
                active
                  ? "bg-[var(--surface-elevated)] text-[var(--text)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
              }`}
            >
              {active && (
                <span
                  aria-hidden="true"
                  className="absolute top-1.5 bottom-1.5 left-0 w-[3px] rounded-r-full bg-[var(--accent)]"
                />
              )}
              <Icon
                className={`h-4 w-4 shrink-0 ${
                  active ? "text-[var(--accent)]" : "text-[var(--text-muted)]"
                }`}
              />
              {!collapsed && <span className="truncate">{label}</span>}
            </button>
          );
        })}
      </nav>

      <div
        className={`flex items-center pt-4 pb-2 ${
          collapsed ? "justify-center px-2" : "justify-between px-4"
        }`}
      >
        {!collapsed && (
          <span className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
            Серверы ({servers.length})
          </span>
        )}
        <Button
          variant="secondary"
          size={collapsed ? "icon" : "sm"}
          onClick={onOpenAddServer}
          title="Добавить сервер"
          className={collapsed ? "h-8 w-8" : "h-7 px-2 text-xs"}
        >
          <Plus className="h-3.5 w-3.5" />
          {!collapsed && "Добавить"}
        </Button>
      </div>

      <div className="flex-1 space-y-1 overflow-y-auto px-2.5 pb-4">
        {servers.length === 0 ? (
          !collapsed && (
            <div className="rounded-[var(--radius-md)] border border-dashed border-[var(--border-strong)] p-4 text-center text-xs text-[var(--text-muted)]">
              Нет добавленных VPS. Нажмите «Добавить» и выберите SSH-алиас.
            </div>
          )
        ) : (
          servers.map((srv) => {
            const selected = srv.id === selectedServerId;
            if (collapsed) {
              return (
                <button
                  key={srv.id}
                  type="button"
                  onClick={() => onSelectServer(srv.id)}
                  title={`${srv.name} (ssh ${srv.ssh_alias})`}
                  className={`relative flex w-full flex-col items-center justify-center rounded-[var(--radius-md)] border py-2 transition-colors ${
                    selected
                      ? "border-[var(--border-strong)] bg-[var(--surface-elevated)]"
                      : "border-transparent hover:bg-[var(--surface-hover)]"
                  }`}
                >
                  {selected && (
                    <span
                      aria-hidden="true"
                      className="absolute top-1.5 bottom-1.5 left-0 w-[3px] rounded-r-full bg-[var(--accent)]"
                    />
                  )}
                  <span
                    className={`h-2 w-2 rounded-full ${statusDotClass(srv.tunnel?.state)}`}
                  />
                  <span className="mt-1 max-w-full truncate px-1 text-[11px] font-medium text-[var(--text)]">
                    {srv.name.slice(0, 4)}
                  </span>
                </button>
              );
            }

            return (
              <div
                key={srv.id}
                className={`group relative flex items-center justify-between rounded-[var(--radius-md)] border px-2.5 py-2 transition-colors duration-150 ${
                  selected
                    ? "border-[var(--border-strong)] bg-[var(--surface-elevated)]"
                    : "border-transparent hover:bg-[var(--surface-hover)]"
                }`}
              >
                {selected && (
                  <span
                    aria-hidden="true"
                    className="absolute top-2 bottom-2 left-0 w-[3px] rounded-r-full bg-[var(--accent)]"
                  />
                )}
                <button
                  type="button"
                  onClick={() => onSelectServer(srv.id)}
                  className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                >
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full transition-colors ${statusDotClass(srv.tunnel?.state)}`}
                  />
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium text-[var(--text)]">
                      {srv.name}
                    </div>
                    <div className="font-mono-tabular truncate text-xs text-[var(--text-muted)]">
                      ssh {srv.ssh_alias}
                    </div>
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => onDeleteServer(srv.id)}
                  title="Удалить из локального реестра"
                  aria-label={`Удалить сервер ${srv.name}`}
                  className="ml-1.5 rounded-[var(--radius-sm)] p-1 text-[var(--text-muted)] opacity-0 transition hover:bg-[var(--err-soft)] hover:text-[var(--err)] focus-visible:opacity-100 group-hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })
        )}
      </div>

      <div className="border-t border-[var(--border)] p-2.5">
        {collapsed ? (
          <div className="flex flex-col items-center gap-1.5">
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleDark}
              title={darkMode ? "Светлая тема" : "Тёмная тема"}
              className="h-8 w-8"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleAdvanced}
              title={`Режим: ${advancedMode ? "Advanced" : "Lite"}`}
              className="h-8 w-8"
            >
              <SlidersHorizontal
                className={`h-4 w-4 ${advancedMode ? "text-[var(--accent)]" : ""}`}
              />
            </Button>
          </div>
        ) : (
          <button
            type="button"
            onClick={onToggleAdvanced}
            className="flex w-full items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
          >
            <span className="flex items-center gap-2">
              <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Режим
            </span>
            <span
              className={`font-mono-tabular rounded px-1.5 py-0.5 text-[11px] font-medium ${
                advancedMode
                  ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "bg-[var(--surface-elevated)] text-[var(--text-secondary)]"
              }`}
            >
              {advancedMode ? "Advanced" : "Lite"}
            </span>
          </button>
        )}
      </div>
    </aside>
  );
}
