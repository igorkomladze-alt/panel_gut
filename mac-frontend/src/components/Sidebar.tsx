import {
  Activity,
  Archive,
  GitBranch,
  KeyRound,
  LayoutDashboard,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plug,
  Plus,
  Route,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Trash2,
} from "lucide-react";
import { motion } from "motion/react";
import type { ServerItem } from "../types";
import { Button } from "./ui";

export type PageTab =
  | "overview"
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
      return "bg-[var(--ok)] shadow-[0_0_8px_var(--ok)]";
    case "connecting":
      return "bg-[var(--warn)] animate-pulse";
    case "error":
      return "bg-[var(--err)] shadow-[0_0_8px_var(--err)]";
    default:
      return "bg-[var(--text-muted)]/45";
  }
}

function shortNodeCode(name: string, fallbackAlias: string): string {
  const cleaned = name
    .replace(/[\u{1F1E6}-\u{1F1FF}]/gu, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
  const base = cleaned || fallbackAlias;
  return base.slice(0, 3);
}

function GutPanelMark() {
  return (
    <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--radius-sm)] border border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)] shadow-[var(--specular)]">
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
  const fleetNav: { id: PageTab; label: string; icon: typeof Activity }[] = [
    { id: "overview", label: "Сводка", icon: LayoutDashboard },
    { id: "accesses", label: "Клиенты и доступы", icon: KeyRound },
    { id: "cascade", label: "Каскад (Цепочки)", icon: GitBranch },
    { id: "integrations", label: "Интеграции", icon: Plug },
    { id: "diagnostics", label: "Диагностика", icon: ShieldCheck },
  ];

  const nodeNav: { id: PageTab; label: string; icon: typeof Activity }[] = [
    { id: "dashboard", label: "Сервер", icon: Activity },
    { id: "routing", label: "Маршрутизация / РКН", icon: Route },
    { id: "backups", label: "Инструменты и бэкапы", icon: Archive },
  ];

  const renderNavItem = ({
    id,
    label,
    icon: Icon,
  }: {
    id: PageTab;
    label: string;
    icon: typeof Activity;
  }) => {
    const active = activeTab === id;
    return (
      <button
        key={id}
        type="button"
        onClick={() => onSelectTab(id)}
        title={collapsed ? label : undefined}
        aria-label={label}
        aria-current={active ? "page" : undefined}
        className={`relative flex w-full items-center rounded-[var(--radius-sm)] text-[13.5px] font-medium transition-colors duration-150 ${
          collapsed ? "justify-center p-2.5" : "gap-2.5 px-3 py-2"
        } ${
          active
            ? "text-[var(--text)]"
            : "text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
        }`}
      >
        {active && (
          <motion.span
            layoutId="gutpanel-sidebar-active-pill"
            transition={{ type: "spring", stiffness: 460, damping: 36 }}
            aria-hidden="true"
            className="absolute inset-0 rounded-[var(--radius-sm)] border border-[var(--accent-border)] bg-[var(--accent-soft)] shadow-[var(--specular)]"
          />
        )}
        <Icon
          className={`relative z-10 h-4 w-4 shrink-0 transition-colors ${
            active ? "text-[var(--accent)]" : "text-[var(--text-muted)]"
          }`}
        />
        {!collapsed && <span className="relative z-10 truncate">{label}</span>}
      </button>
    );
  };

  return (
    <aside
      className={`flex shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-sidebar)] backdrop-blur-xl transition-[width] duration-200 ${
        collapsed ? "w-[68px]" : "w-[264px]"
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
                <div className="truncate text-[15px] font-semibold tracking-[-0.015em] text-[var(--text)]">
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

      <div className="border-b border-[var(--border)] p-2.5">
        <button
          type="button"
          onClick={onOpenCommandPalette}
          title="Быстрый переход и команды (⌘K)"
          aria-label="Поиск команд (⌘K)"
          className={`flex w-full items-center rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface-2)] text-xs text-[var(--text-muted)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)] ${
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

      <nav aria-label="Основная навигация" className="space-y-3 border-b border-[var(--border)] p-2.5">
        <div className="space-y-0.5">
          {!collapsed && (
            <div className="px-3 pb-1 text-[10.5px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              Флот
            </div>
          )}
          {fleetNav.map(renderNavItem)}
        </div>

        <div className="space-y-0.5 border-t border-[var(--border)] pt-2.5">
          {!collapsed && (
            <div className="px-3 pb-1 text-[10.5px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              Управление узлом
            </div>
          )}
          {nodeNav.map(renderNavItem)}
        </div>
      </nav>

      <div
        className={`flex items-center pt-3.5 pb-2 ${
          collapsed ? "justify-center px-2" : "justify-between px-4"
        }`}
      >
        {!collapsed && (
          <span className="text-[10.5px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
            Узлы ({servers.length})
          </span>
        )}
        <Button
          variant="secondary"
          size={collapsed ? "icon" : "sm"}
          onClick={onOpenAddServer}
          title="Добавить VPS"
          aria-label="Добавить VPS"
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
                  onClick={() => {
                    onSelectServer(srv.id);
                    if (activeTab === "overview") onSelectTab("dashboard");
                  }}
                  title={`${srv.name} (ssh ${srv.ssh_alias})`}
                  aria-label={`Выбрать сервер ${srv.name}`}
                  className={`relative flex w-full flex-col items-center justify-center rounded-[var(--radius-md)] border py-2 transition-colors ${
                    selected
                      ? "border-[var(--border-strong)] bg-[var(--surface-2)]"
                      : "border-transparent hover:bg-[var(--surface-hover)]"
                  }`}
                >
                  <span
                    className={`h-2 w-2 rounded-full ${statusDotClass(srv.tunnel?.state)}`}
                  />
                  <span className="font-mono-tabular mt-1 max-w-full truncate px-1 text-[10.5px] font-semibold text-[var(--text)]">
                    {shortNodeCode(srv.name, srv.ssh_alias)}
                  </span>
                </button>
              );
            }

            return (
              <div
                key={srv.id}
                className={`group relative flex items-center justify-between rounded-[var(--radius-md)] border px-2.5 py-2 transition-colors duration-150 ${
                  selected
                    ? "border-[var(--border-strong)] bg-[var(--surface-2)] shadow-[var(--specular)]"
                    : "border-transparent hover:bg-[var(--surface-hover)]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => {
                    onSelectServer(srv.id);
                    if (activeTab === "overview") onSelectTab("dashboard");
                  }}
                  className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                >
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full transition-colors ${statusDotClass(srv.tunnel?.state)}`}
                  />
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium text-[var(--text)]">
                      {srv.name}
                    </div>
                    <div className="font-mono-tabular truncate text-[11.5px] text-[var(--text-muted)]">
                      {srv.domain || `ssh ${srv.ssh_alias}`}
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
              aria-label={darkMode ? "Включить светлую тему" : "Включить тёмную тему"}
              className="h-8 w-8"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleAdvanced}
              title={`Режим: ${advancedMode ? "Advanced" : "Lite"}`}
              aria-label={`Переключить режим (сейчас ${advancedMode ? "Advanced" : "Lite"})`}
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
            className="flex w-full items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]"
          >
            <span className="flex items-center gap-2">
              <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              Режим интерфейса
            </span>
            <span
              className={`font-mono-tabular rounded px-1.5 py-0.5 text-[11px] font-medium ${
                advancedMode
                  ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "bg-[var(--surface)] text-[var(--text-secondary)]"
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
