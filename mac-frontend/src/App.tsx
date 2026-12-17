import { useCallback, useEffect, useState } from "react";
import { Menu, Plug, PlugZap, X } from "lucide-react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { api } from "./api/client";
import { AddServerModal } from "./components/AddServerModal";
import { BootstrapServerModal } from "./components/BootstrapServerModal";
import { CommandPalette } from "./components/CommandPalette";
import { DeleteServerModal, type DeleteServerMode } from "./components/DeleteServerModal";
import { EditServerModal } from "./components/EditServerModal";
import { InstallProgressBar } from "./components/InstallProgressBar";
import { Sidebar, type PageTab } from "./components/Sidebar";
import { Badge, Button, ConfirmDialog, ToastProvider } from "./components/ui";
import { AccessesPage } from "./pages/AccessesPage";
import { BackupsPage } from "./pages/BackupsPage";
import { CascadePage } from "./pages/CascadePage";
import { DashboardPage } from "./pages/DashboardPage";
import { DiagnosticsPage } from "./pages/DiagnosticsPage";
import { IntegrationsPage } from "./pages/IntegrationsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { RoutingPage } from "./pages/RoutingPage";
import type {
  InstallJobStatus,
  ServerCreatePayload,
  ServerItem,
  ServerUpdatePayload,
} from "./types";

const NODE_SCOPED_TABS = new Set<PageTab>(["routing", "backups"]);

export function App() {
  const [servers, setServers] = useState<ServerItem[]>([]);
  const [selectedServerId, setSelectedServerId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<PageTab>("overview");
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [bootstrapModalOpen, setBootstrapModalOpen] = useState(false);
  const [deleteTargetServer, setDeleteTargetServer] = useState<ServerItem | null>(null);
  const [activeInstallJob, setActiveInstallJob] = useState<InstallJobStatus | null>(null);
  const [darkMode, setDarkMode] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem("gutpanel.darkMode");
      return saved === null ? true : saved === "1";
    } catch {
      return true;
    }
  });
  const [advancedMode, setAdvancedMode] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("gutpanel.advancedMode") === "1";
    } catch {
      return false;
    }
  });
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("gutpanel.sidebarCollapsed") === "1";
    } catch {
      return false;
    }
  });
  const [cmdOpen, setCmdOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [tunnelBusy, setTunnelBusy] = useState(false);
  const [tunnelError, setTunnelError] = useState<string | null>(null);
  const [confirmDisconnectOpen, setConfirmDisconnectOpen] = useState(false);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", darkMode);
    try {
      window.localStorage.setItem("gutpanel.darkMode", darkMode ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  }, [darkMode]);

  useEffect(() => {
    try {
      window.localStorage.setItem("gutpanel.advancedMode", advancedMode ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  }, [advancedMode]);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        "gutpanel.sidebarCollapsed",
        sidebarCollapsed ? "1" : "0"
      );
    } catch {
      // ignore storage errors
    }
  }, [sidebarCollapsed]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const refreshServers = useCallback(async () => {
    try {
      const list = await api.listServers();
      setServers(list);
      setBackendError(null);
      setSelectedServerId((prev) => {
        if (prev && list.some((s) => s.id === prev)) return prev;
        return list[0]?.id ?? null;
      });
    } catch (err) {
      setBackendError(
        err instanceof Error
          ? err.message
          : "mac-backend (127.0.0.1:8797) недоступен"
      );
    }
  }, []);

  useEffect(() => {
    void refreshServers();
    api
      .listInstallJobs()
      .then((jobs) => {
        const running = jobs.find((j) => j.status === "running");
        if (running) setActiveInstallJob(running);
      })
      .catch(() => {
        // ignore startup check errors
      });
  }, [refreshServers]);

  useEffect(() => {
    if (!activeInstallJob || activeInstallJob.status !== "running") return;
    let cancelled = false;
    const poll = async () => {
      try {
        const fresh = await api.getInstallJob(activeInstallJob.job_id);
        if (cancelled) return;
        setActiveInstallJob(fresh);
        if (fresh.status !== "running") {
          void refreshServers();
        }
      } catch {
        // transient network error; retry on next tick
      }
    };
    const timer = window.setInterval(() => {
      void poll();
    }, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeInstallJob?.job_id, activeInstallJob?.status, refreshServers]);

  const handleAddServer = async (
    payload: ServerCreatePayload,
    openBootstrap: boolean
  ) => {
    const created = await api.createServer(payload);
    await refreshServers();
    setSelectedServerId(created.id);
    if (openBootstrap) {
      setActiveTab("dashboard");
      setBootstrapModalOpen(true);
    }
  };

  const handleRequestDeleteServer = (id: string) => {
    const target = servers.find((s) => s.id === id) ?? null;
    if (target) {
      setDeleteTargetServer(target);
    }
  };

  const handleConfirmDeleteServer = async (
    id: string,
    mode: DeleteServerMode,
    deleteBackups: boolean
  ) => {
    const job = await api.startDeleteServer(id, mode, deleteBackups);
    setActiveInstallJob(job);
  };

  const handleUpdateServer = async (id: string, payload: ServerUpdatePayload) => {
    await api.updateServer(id, payload);
    await refreshServers();
  };

  const selectedServer = servers.find((s) => s.id === selectedServerId) ?? null;
  const selectedConnected = selectedServer?.tunnel?.state === "connected";

  const executeToggleTunnel = async () => {
    if (!selectedServer || tunnelBusy) return;
    setTunnelBusy(true);
    setTunnelError(null);
    try {
      if (selectedConnected) {
        await api.disconnectServer(selectedServer.id);
      } else {
        await api.connectServer(selectedServer.id);
      }
      setConfirmDisconnectOpen(false);
      await refreshServers();
    } catch (err) {
      setTunnelError(
        err instanceof Error ? err.message : "Не удалось изменить состояние SSH-туннеля"
      );
    } finally {
      setTunnelBusy(false);
    }
  };

  const hasOfflineServer = servers.some((s) => s.tunnel?.state === "error");

  return (
    <MotionConfig reducedMotion="user">
      <ToastProvider>
        <div
          className={`flex h-screen overflow-hidden bg-[var(--bg)] text-[var(--text)] ${
            hasOfflineServer ? "gut-ambient-canvas-warn" : "gut-ambient-canvas"
          }`}
        >
          <div className="hidden md:flex">
            <Sidebar
              servers={servers}
              selectedServerId={selectedServerId}
              onSelectServer={setSelectedServerId}
              onOpenAddServer={() => setAddModalOpen(true)}
              onDeleteServer={(id) => handleRequestDeleteServer(id)}
              activeTab={activeTab}
              onSelectTab={setActiveTab}
              darkMode={darkMode}
              onToggleDark={() => setDarkMode((v) => !v)}
              advancedMode={advancedMode}
              onToggleAdvanced={() => setAdvancedMode((v) => !v)}
              collapsed={sidebarCollapsed}
              onToggleCollapsed={() => setSidebarCollapsed((v) => !v)}
              onOpenCommandPalette={() => setCmdOpen(true)}
            />
          </div>

          <AnimatePresence>
            {mobileMenuOpen && (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                className="fixed inset-0 z-40 flex md:hidden"
                role="dialog"
                aria-modal="true"
                aria-label="Навигация"
              >
                <div
                  className="fixed inset-0 bg-black/55 backdrop-blur-sm"
                  onClick={() => setMobileMenuOpen(false)}
                />
                <motion.div
                  initial={{ x: "-100%" }}
                  animate={{ x: 0 }}
                  exit={{ x: "-100%" }}
                  transition={{ type: "spring", stiffness: 380, damping: 36 }}
                  className="relative z-10 flex h-full"
                >
                  <Sidebar
                    servers={servers}
                    selectedServerId={selectedServerId}
                    onSelectServer={(id) => {
                      setSelectedServerId(id);
                      setMobileMenuOpen(false);
                    }}
                    onOpenAddServer={() => {
                      setMobileMenuOpen(false);
                      setAddModalOpen(true);
                    }}
                    onDeleteServer={(id) => {
                      setMobileMenuOpen(false);
                      handleRequestDeleteServer(id);
                    }}
                    activeTab={activeTab}
                    onSelectTab={(tab) => {
                      setActiveTab(tab);
                      setMobileMenuOpen(false);
                    }}
                    darkMode={darkMode}
                    onToggleDark={() => setDarkMode((v) => !v)}
                    advancedMode={advancedMode}
                    onToggleAdvanced={() => setAdvancedMode((v) => !v)}
                    collapsed={false}
                    onToggleCollapsed={() => setMobileMenuOpen(false)}
                    onOpenCommandPalette={() => {
                      setMobileMenuOpen(false);
                      setCmdOpen(true);
                    }}
                  />
                  <button
                    type="button"
                    aria-label="Закрыть меню"
                    onClick={() => setMobileMenuOpen(false)}
                    className="gut-glass-elevated m-2 flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text)]"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </motion.div>
              </motion.div>
            )}
          </AnimatePresence>

          <main className="flex-1 overflow-y-auto">
            <div className="sticky top-0 z-20 flex items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--bg-sidebar)] px-4 py-2.5 backdrop-blur-xl md:hidden">
              <button
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                aria-label="Открыть меню навигации"
                className="inline-flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs font-medium text-[var(--text)]"
              >
                <Menu className="h-4 w-4" />
                Меню
              </button>
              <span className="truncate text-xs font-semibold text-[var(--text)]">
                {selectedServer ? selectedServer.name : "GutPanel"}
              </span>
            </div>

            {NODE_SCOPED_TABS.has(activeTab) && selectedServer && (
              <div className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] bg-[var(--bg-sidebar)] px-6 py-2.5 backdrop-blur-xl lg:px-8">
                <div className="flex min-w-0 flex-wrap items-center gap-2.5">
                  <span className="truncate text-sm font-semibold text-[var(--text)]">
                    {selectedServer.name}
                  </span>
                  <Badge tone={selectedConnected ? "ok" : "neutral"} dot>
                    {selectedConnected ? "Туннель активен" : "Отключён"}
                  </Badge>
                  <span className="font-mono-tabular truncate text-xs text-[var(--text-muted)]">
                    ssh {selectedServer.ssh_alias}
                    {selectedServer.domain ? ` · ${selectedServer.domain}` : ""}
                    {selectedServer.host ? ` · ${selectedServer.host}` : ""}
                  </span>
                </div>
                <Button
                  variant={selectedConnected ? "ghost" : "primary"}
                  size="sm"
                  disabled={tunnelBusy}
                  onClick={() => {
                    if (selectedConnected) {
                      setConfirmDisconnectOpen(true);
                    } else {
                      void executeToggleTunnel();
                    }
                  }}
                >
                  {selectedConnected ? (
                    <Plug className="h-3.5 w-3.5" />
                  ) : (
                    <PlugZap className="h-3.5 w-3.5" />
                  )}
                  {tunnelBusy
                    ? "..."
                    : selectedConnected
                      ? "Отключить"
                      : "Подключиться"}
                </Button>
              </div>
            )}

            <div className="w-full px-6 py-5 lg:px-8">
              {tunnelError && (
                <div className="mb-5 flex items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--err-border)] bg-[var(--err-soft)] px-4 py-3 text-[13px] text-[var(--err)]">
                  <span>Ошибка SSH-туннеля: {tunnelError}</span>
                  <button
                    type="button"
                    onClick={() => setTunnelError(null)}
                    className="shrink-0 text-xs font-medium underline hover:opacity-80"
                  >
                    Скрыть
                  </button>
                </div>
              )}

              {backendError && (
                <div className="mb-5 flex items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-4 py-3 text-[13px] text-[var(--warn)]">
                  <span>
                    Нет связи с локальным Control Plane (<code className="font-mono">127.0.0.1:8797</code>): {backendError}
                  </span>
                  <button
                    type="button"
                    onClick={() => void refreshServers()}
                    className="shrink-0 rounded-md border border-[var(--warn-border)] px-3 py-1.5 text-xs font-medium"
                  >
                    Повторить
                  </button>
                </div>
              )}

              <AnimatePresence mode="wait">
                <motion.div
                  key={activeTab}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                >
                  {!(backendError && servers.length === 0) && activeTab === "overview" && (
                    <OverviewPage
                      servers={servers}
                      onSelectServer={setSelectedServerId}
                      onSelectTab={setActiveTab}
                      onRefreshServers={refreshServers}
                      onOpenAddServer={() => setAddModalOpen(true)}
                    />
                  )}
                  {!(backendError && servers.length === 0) && activeTab === "dashboard" && (
                    <DashboardPage
                      server={selectedServer}
                      servers={servers}
                      advancedMode={advancedMode}
                      onSelectServer={setSelectedServerId}
                      onRefreshServers={refreshServers}
                      onOpenAddServer={() => setAddModalOpen(true)}
                      onOpenEditServer={() => setEditModalOpen(true)}
                      onOpenBootstrap={() => setBootstrapModalOpen(true)}
                    />
                  )}
                  {activeTab === "accesses" && <AccessesPage server={selectedServer} />}
                  {activeTab === "routing" && <RoutingPage server={selectedServer} />}
                  {activeTab === "cascade" && (
                    <CascadePage
                      servers={servers}
                      onOpenAddServer={() => setAddModalOpen(true)}
                    />
                  )}
                  {activeTab === "backups" && <BackupsPage server={selectedServer} />}
                  {activeTab === "integrations" && (
                    <IntegrationsPage server={selectedServer} servers={servers} />
                  )}
                  {activeTab === "diagnostics" && (
                    <DiagnosticsPage
                      server={selectedServer}
                      servers={servers}
                      onRefreshServers={refreshServers}
                    />
                  )}
                </motion.div>
              </AnimatePresence>
            </div>
          </main>

          <ConfirmDialog
            open={confirmDisconnectOpen}
            title="Отключить SSH-туннель управления?"
            description={`Панель временно перестанет управлять ${selectedServer?.name ?? "узлом"}.\n\nVPN-сервисы и подключения пользователей на сервере продолжат работать.`}
            confirmLabel="Отключить"
            danger={false}
            busy={tunnelBusy}
            onConfirm={() => void executeToggleTunnel()}
            onCancel={() => setConfirmDisconnectOpen(false)}
          />

          <AddServerModal
            open={addModalOpen}
            onClose={() => setAddModalOpen(false)}
            onSubmit={handleAddServer}
          />

          <EditServerModal
            server={selectedServer}
            open={editModalOpen}
            onClose={() => setEditModalOpen(false)}
            onSubmit={handleUpdateServer}
          />

          <BootstrapServerModal
            server={selectedServer}
            open={bootstrapModalOpen}
            onClose={() => setBootstrapModalOpen(false)}
            onFinished={refreshServers}
            onStarted={(job) => setActiveInstallJob(job)}
          />

          <DeleteServerModal
            server={deleteTargetServer}
            onClose={() => setDeleteTargetServer(null)}
            onConfirm={handleConfirmDeleteServer}
          />

          <InstallProgressBar
            job={activeInstallJob}
            onDismiss={() => setActiveInstallJob(null)}
          />

          <CommandPalette
            open={cmdOpen}
            onClose={() => setCmdOpen(false)}
            servers={servers}
            selectedServer={selectedServer}
            darkMode={darkMode}
            advancedMode={advancedMode}
            onSelectTab={setActiveTab}
            onSelectServer={setSelectedServerId}
            onOpenAddServer={() => setAddModalOpen(true)}
            onOpenBootstrap={() => setBootstrapModalOpen(true)}
            onToggleTunnel={() => {
              if (selectedConnected) {
                setConfirmDisconnectOpen(true);
              } else {
                void executeToggleTunnel();
              }
            }}
            onToggleDark={() => setDarkMode((v) => !v)}
            onToggleAdvanced={() => setAdvancedMode((v) => !v)}
          />
        </div>
      </ToastProvider>
    </MotionConfig>
  );
}

export default App;
