import type {
  AmneziaWGProfile,
  BackupItem,
  BbrStatus,
  BootstrapReport,
  BootstrapServerPayload,
  BotConfigPayload,
  BotIntegrationStatus,
  BotRuntimeStatus,
  CascadeCreatePayload,
  CascadeItem,
  ClientCreatePayload,
  ClientRecord,
  ClientRenewPayload,
  DoctorReport,
  FleetHealthReport,
  InstallJobStatus,
  KeeneticProfile,
  KeeneticPushResult,
  KeeneticTestResult,
  PreflightReport,
  RoutingCategory,
  RoutingMode,
  RoutingProfile,
  ServerCreatePayload,
  ServerDecoyState,
  SubscriptionSettings,
  UnifiedDecoyPayload,
  UnifiedCertificateStatus,
  UnifiedDecoyResult,
  UnifiedTlsResult,
  ServerItem,
  ServerSecurityStatus,
  ServerUpdatePayload,
  ServiceStatus,
  SniProbeResult,
  SSHHostEntry,
  SshPortChangeResult,
  SubscriptionBundle,
  SyncAllResult,
  SystemMetrics,
  TunnelStatus,
  WatchdogSettingsPublic,
  WatchdogStatus,
} from "../types";

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      "X-VPSPanel-Client": "web",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!resp.ok) {
    const text = await resp.text();
    let message = `HTTP ${resp.status}`;
    if (text) {
      try {
        const data = JSON.parse(text) as { detail?: unknown };
        if (data?.detail) {
          message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
        } else {
          message = text;
        }
      } catch {
        message = text;
      }
    }
    throw new Error(message);
  }

  return resp.json() as Promise<T>;
}

export const api = {
  health: () => apiFetch<{ status: string; version: string }>("/api/health"),
  sshAliases: () => apiFetch<SSHHostEntry[]>("/api/ssh/aliases"),
  geoipLookup: (host: string) =>
    apiFetch<{ ip: string; country_code: string; country_name: string; flag: string }>(
      `/api/geoip?host=${encodeURIComponent(host)}`
    ),

  listServers: () => apiFetch<ServerItem[]>("/api/servers"),
  getFleetHealth: (forceSecurity = false, fresh = false) => {
    const params = new URLSearchParams();
    if (forceSecurity) params.set("force_security", "true");
    if (fresh) params.set("fresh", "true");
    const qs = params.toString();
    return apiFetch<FleetHealthReport>(`/api/fleet/health${qs ? `?${qs}` : ""}`);
  },
  getFleetStreamUrl: () => "/api/fleet/stream",
  getWatchdogStatus: () => apiFetch<WatchdogStatus>("/api/watchdog/status"),
  updateWatchdogSettings: (payload: {
    auto_connect_on_startup?: boolean;
    auto_reconnect?: boolean;
    alerts_enabled?: boolean;
    macos_notifications?: boolean;
    telegram_enabled?: boolean;
    telegram_bot_token?: string;
    clear_telegram_token?: boolean;
    telegram_chat_id?: string;
    check_interval_seconds?: number;
  }) =>
    apiFetch<WatchdogSettingsPublic>("/api/watchdog/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testWatchdogAlert: (channel: "macos" | "telegram" | "all" = "macos") =>
    apiFetch<{
      ok: boolean;
      results: Record<string, { ok: boolean; message: string }>;
    }>("/api/watchdog/test-alert", {
      method: "POST",
      body: JSON.stringify({ channel }),
    }),
  connectAllServers: () =>
    apiFetch<{
      ok: boolean;
      connected: number;
      ssh_connected?: number;
      agent_ready?: number;
      clients_applied?: number;
      total: number;
      results: {
        server_id: string;
        name: string;
        state: string;
        ssh_connected?: boolean;
        agent_ready?: boolean;
        clients_applied?: boolean;
        error?: string | null;
      }[];
    }>("/api/servers/connect-all", { method: "POST" }),
  getServerDecoy: (serverId: string) =>
    apiFetch<ServerDecoyState>(`/api/servers/${serverId}/decoy`),
  applyServerDecoy: (serverId: string, template: string, customHtml = "") =>
    apiFetch<{ ok: boolean; template: string; resolved_template: string; message: string }>(
      `/api/servers/${serverId}/decoy`,
      {
        method: "POST",
        body: JSON.stringify({ template, custom_html: customHtml }),
      }
    ),
  createServer: (payload: ServerCreatePayload) =>
    apiFetch<ServerItem>("/api/servers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateServer: (id: string, payload: ServerUpdatePayload) =>
    apiFetch<ServerItem>(`/api/servers/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  listServerCascadeDependencies: (id: string) =>
    apiFetch<
      Array<{ cascade_id: string; name: string; role: string; status: string }>
    >(`/api/servers/${id}/cascade-dependencies`),
  deleteServer: (id: string, deleteBackups = false) =>
    apiFetch<{ deleted: boolean; backups_deleted?: boolean }>(
      `/api/servers/${id}?delete_backups=${deleteBackups ? "true" : "false"}`,
      { method: "DELETE" }
    ),
  startDeleteServer: (
    id: string,
    mode: "panel_only" | "clean_stack" | "clean_vps",
    deleteBackups = false
  ) =>
    apiFetch<InstallJobStatus>(`/api/servers/${id}/delete/start`, {
      method: "POST",
      body: JSON.stringify({ mode, delete_backups: deleteBackups }),
    }),
  getSubscriptionSettings: (includeCertificates = true) =>
    apiFetch<SubscriptionSettings>(
      `/api/settings/subscription${includeCertificates ? "" : "?include_certificates=false"}`
    ),
  updateSubscriptionSettings: (
    unified_domain: string,
    decoy?: UnifiedDecoyPayload,
    tls?: { tls_email?: string; issue_certificate?: boolean },
    multi_server_ids?: string[] | null
  ) =>
    apiFetch<{
      unified_domain: string;
      tls_email: string;
      multi_server_ids?: string[] | null;
      republished_servers: number;
      republished_subscriptions: number;
      decoy: UnifiedDecoyResult;
      tls: UnifiedTlsResult;
      certificates: UnifiedCertificateStatus[];
    }>("/api/settings/subscription", {
      method: "PUT",
      body: JSON.stringify({
        unified_domain,
        ...(decoy ? { decoy } : {}),
        ...(tls ?? {}),
        ...(multi_server_ids !== undefined ? { multi_server_ids } : {}),
      }),
    }),

  connectServer: (id: string) =>
    apiFetch<TunnelStatus>(`/api/servers/${id}/connect`, { method: "POST" }),
  disconnectServer: (id: string) =>
    apiFetch<TunnelStatus>(`/api/servers/${id}/disconnect`, { method: "POST" }),
  preflightServer: (id: string) =>
    apiFetch<PreflightReport>(`/api/servers/${id}/preflight`, { method: "POST" }),
  bootstrapServer: (id: string, payload: BootstrapServerPayload) =>
    apiFetch<BootstrapReport>(`/api/servers/${id}/bootstrap`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  startBootstrapServer: (id: string, payload: BootstrapServerPayload) =>
    apiFetch<InstallJobStatus>(`/api/servers/${id}/bootstrap/start`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listInstallJobs: () => apiFetch<InstallJobStatus[]>("/api/jobs"),
  getInstallJob: (jobId: string) => apiFetch<InstallJobStatus>(`/api/jobs/${jobId}`),
  deployServerStack: (id: string) =>
    apiFetch<{ ok: boolean; message: string }>(`/api/servers/${id}/deploy`, { method: "POST" }),
  syncServerClients: (id: string) =>
    apiFetch<{
      synced: number;
      active: number;
      restarted: string[];
      warnings?: string[];
    }>(`/api/servers/${id}/sync-clients`, { method: "POST" }),
  pollServerStats: (id: string) =>
    apiFetch<{ polled: boolean; updated_clients: number; revoked_clients: string[] }>(
      `/api/servers/${id}/poll-stats`,
      { method: "POST" }
    ),
  issueServerTls: (id: string, domain: string, email = "") =>
    apiFetch<{ ok: boolean; domain: string; message: string; published_subscriptions: number }>(
      `/api/servers/${id}/tls/issue`,
      { method: "POST", body: JSON.stringify({ domain, email }) }
    ),
  toggleServerService: (id: string, service: string, enabled: boolean) =>
    apiFetch<{ ok: boolean; service: string; enabled: boolean }>(
      `/api/servers/${id}/services/${service}/toggle`,
      { method: "POST", body: JSON.stringify({ enabled }) }
    ),
  clientAmneziaWG: (clientId: string, serverId?: string | null) =>
    apiFetch<AmneziaWGProfile>(
      `/api/clients/${clientId}/amneziawg${serverId ? `?server_id=${encodeURIComponent(serverId)}` : ""}`
    ),
  scanServerSni: (serverId: string, extraDomains: string[] = []) =>
    apiFetch<SniProbeResult[]>(`/api/servers/${serverId}/tools/scan-sni`, {
      method: "POST",
      body: JSON.stringify({ extra_domains: extraDomains }),
    }),
  applyServerSni: (serverId: string, realitySni: string) =>
    apiFetch<{ ok: boolean; reality_sni: string }>(`/api/servers/${serverId}/tools/apply-sni`, {
      method: "POST",
      body: JSON.stringify({ reality_sni: realitySni }),
    }),
  getServerBbr: (serverId: string) =>
    apiFetch<BbrStatus>(`/api/servers/${serverId}/tools/bbr`),
  enableServerBbr: (serverId: string) =>
    apiFetch<BbrStatus>(`/api/servers/${serverId}/tools/bbr/enable`, { method: "POST" }),
  disableServerBbr: (serverId: string) =>
    apiFetch<BbrStatus>(`/api/servers/${serverId}/tools/bbr/disable`, { method: "POST" }),
  listServerBackups: (serverId: string) =>
    apiFetch<BackupItem[]>(`/api/servers/${serverId}/backups`),
  listUnattachedBackups: () => apiFetch<BackupItem[]>("/api/backups/unattached"),
  attachServerBackup: (serverId: string, backupId: string) =>
    apiFetch<BackupItem>(`/api/servers/${serverId}/backups/${backupId}/attach`, {
      method: "POST",
    }),
  createServerBackup: (serverId: string) =>
    apiFetch<BackupItem>(`/api/servers/${serverId}/backups`, { method: "POST" }),
  restoreServerBackup: (serverId: string, backupId: string) =>
    apiFetch<{ ok: boolean; restored_files: number }>(
      `/api/servers/${serverId}/backups/${backupId}/restore`,
      { method: "POST" }
    ),
  deleteServerBackup: (serverId: string, backupId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/servers/${serverId}/backups/${backupId}`, {
      method: "DELETE",
    }),

  agentMetrics: (id: string) =>
    apiFetch<SystemMetrics>(`/api/servers/${id}/agent/system/metrics`),
  agentServices: (id: string) =>
    apiFetch<ServiceStatus[]>(`/api/servers/${id}/agent/services`),
  agentServiceAction: (
    id: string,
    service: string,
    action: "start" | "stop" | "restart" | "apply"
  ) =>
    apiFetch<{ ok: boolean; message: string }>(
      `/api/servers/${id}/agent/services/${service}/action`,
      {
        method: "POST",
        body: JSON.stringify({ action }),
      }
    ),
  agentDoctor: (id: string) =>
    apiFetch<DoctorReport>(`/api/servers/${id}/agent/doctor`),

  // Control Plane Clients (SQLite on always-on Mac)
  listClients: () => apiFetch<ClientRecord[]>("/api/clients"),
  createClient: (payload: ClientCreatePayload) =>
    apiFetch<ClientRecord>("/api/clients", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateClient: (id: string, payload: Record<string, unknown>) =>
    apiFetch<ClientRecord>(`/api/clients/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  bulkUpdateClientAccess: (payload: {
    target_type: "server" | "cascade";
    target_id: string;
    action: "enable" | "disable";
    scope: "all" | "selected";
    client_ids?: string[];
  }) =>
    apiFetch<{
      ok: boolean;
      affected_clients: number;
      total_clients: number;
      multi_server_ids?: string[] | null;
      cascade?: CascadeItem | null;
      sync: SyncAllResult;
    }>("/api/clients/bulk-access", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  renewClient: (id: string, payload: ClientRenewPayload) =>
    apiFetch<ClientRecord>(`/api/clients/${id}/renew`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteClient: (id: string) =>
    apiFetch<{ deleted: boolean; sync?: import("../types").SyncServersResult }>(`/api/clients/${id}`, {
      method: "DELETE",
    }),
  exportClient: (clientId: string, serverId?: string | null) =>
    apiFetch<SubscriptionBundle>(
      `/api/clients/${clientId}/export${serverId ? `?server_id=${encodeURIComponent(serverId)}` : ""}`
    ),

  // Routing & Split Tunneling
  routingCategories: () => apiFetch<RoutingCategory[]>("/api/routing/categories"),
  routingProfile: () => apiFetch<RoutingProfile>("/api/routing/profile"),
  updateRoutingProfile: (payload: {
    mode: RoutingMode;
    categories: string[];
    custom_vpn_domains: string[];
    custom_direct_domains: string[];
  }) =>
    apiFetch<RoutingProfile>("/api/routing/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  routingPreview: () =>
    apiFetch<{
      profile: RoutingProfile;
      xkeen_05_routing_json: string;
      happ_routing_json: string;
      happ_routing_deeplink: string;
    }>("/api/routing/preview"),

  // Cascades (Server 1 Entry -> Server 2 Exit + Backup Failover)
  listCascades: () => apiFetch<CascadeItem[]>("/api/cascades"),
  createCascade: (payload: CascadeCreatePayload) =>
    apiFetch<CascadeItem>("/api/cascades", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateCascade: (id: string, payload: Partial<CascadeCreatePayload>) =>
    apiFetch<CascadeItem>(`/api/cascades/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteCascade: (id: string) =>
    apiFetch<{ deleted: boolean; cleaned_exit_servers: string[]; warnings: string[] }>(
      `/api/cascades/${id}`,
      { method: "DELETE" }
    ),
  previewCascade: (id: string) =>
    apiFetch<{ cascade: CascadeItem; entry_xray_config_json: string }>(
      `/api/cascades/${id}/preview`
    ),
  applyCascadeLive: (id: string) =>
    apiFetch<{ ok: boolean; cascade: CascadeItem; message: string }>(
      `/api/cascades/${id}/apply`,
      { method: "POST" }
    ),
  clearCascadeLive: (id: string) =>
    apiFetch<{
      ok: boolean;
      cascade: CascadeItem;
      message: string;
      cleaned_exit_servers: string[];
      warnings: string[];
    }>(`/api/cascades/${id}/clear`, { method: "POST" }),
  toggleCascadeFailover: (id: string, active: boolean) =>
    apiFetch<{
      ok: boolean;
      cascade: CascadeItem;
      republished_servers: number;
      total_servers: number;
      message: string;
    }>(`/api/cascades/${id}/failover`, {
      method: "POST",
      body: JSON.stringify({ active }),
    }),

  // Multi-server sync
  syncAllServers: () =>
    apiFetch<SyncAllResult>("/api/servers/sync-all", { method: "POST" }),

  // Direct Keenetic / XKeen push
  getKeeneticProfile: () => apiFetch<KeeneticProfile>("/api/keenetic/profile"),
  saveKeeneticProfile: (payload: KeeneticProfile) =>
    apiFetch<KeeneticProfile>("/api/keenetic/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testKeenetic: () =>
    apiFetch<KeeneticTestResult>("/api/keenetic/test", { method: "POST" }),
  pushKeenetic: (payload: {
    client_id?: string | null;
    server_id?: string | null;
    push_outbounds: boolean;
    push_routing: boolean;
  }) =>
    apiFetch<KeeneticPushResult>("/api/keenetic/push", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Security & Doctor auto-fix
  getServerSecurity: (serverId: string) =>
    apiFetch<ServerSecurityStatus>(`/api/servers/${serverId}/security`),
  hardenServerSecurity: (serverId: string) =>
    apiFetch<{ ok: boolean; security: ServerSecurityStatus; message: string }>(
      `/api/servers/${serverId}/security/harden`,
      { method: "POST" }
    ),
  applyStealthTuning: (
    serverId: string,
    payload: {
      utls_fingerprint?: "chrome" | "safari" | "firefox";
      rotate_xhttp_path?: boolean;
      awg2_mimicry?: boolean;
      awg_protocol_version?: "3.1" | "1.5";
      hysteria2_port_hopping?: string;
      block_bittorrent?: boolean;
      block_ru_traffic?: boolean;
    }
  ) =>
    apiFetch<{
      ok: boolean;
      utls_fingerprint: string;
      xhttp_path: string;
      awg2_mimicry: boolean;
      awg_protocol_version: "3.1" | "1.5";
      hysteria2_port_hopping: string;
      hysteria2_port_hopping_active: boolean;
      block_bittorrent: boolean;
      block_ru_traffic: boolean;
      published_subscriptions: number;
    }>(`/api/servers/${serverId}/tools/stealth-tuning`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  changeServerSshPort: (
    serverId: string,
    newPort: number,
    keepOldPort = true
  ) =>
    apiFetch<SshPortChangeResult>(`/api/servers/${serverId}/security/ssh-port`, {
      method: "POST",
      body: JSON.stringify({ new_port: newPort, keep_old_port: keepOldPort }),
    }),
  runDoctorFix: (serverId: string, fixAction: string) =>
    apiFetch<{ ok: boolean; action: string; message: string }>(
      `/api/servers/${serverId}/doctor/fix`,
      {
        method: "POST",
        body: JSON.stringify({ fix_action: fixAction }),
      }
    ),

  // Bot API & launchd integration
  getBotIntegration: () =>
    apiFetch<BotIntegrationStatus>("/api/integrations/bot"),
  rotateBotToken: () =>
    apiFetch<{ ok: boolean; token: string; message: string }>(
      "/api/integrations/bot/rotate-token",
      { method: "POST" }
    ),
  disableBotToken: () =>
    apiFetch<{ ok: boolean; message: string }>(
      "/api/integrations/bot/disable-token",
      { method: "POST" }
    ),
  getBotRuntime: () =>
    apiFetch<BotRuntimeStatus>("/api/integrations/bot/runtime"),
  saveBotConfig: (payload: BotConfigPayload) =>
    apiFetch<BotRuntimeStatus>("/api/integrations/bot/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  startBot: (payload?: BotConfigPayload) =>
    apiFetch<BotRuntimeStatus>("/api/integrations/bot/start", {
      method: "POST",
      body: payload ? JSON.stringify(payload) : undefined,
    }),
  stopBot: () =>
    apiFetch<BotRuntimeStatus>("/api/integrations/bot/stop", {
      method: "POST",
    }),
  getBotLogs: (lines = 80) =>
    apiFetch<{ lines: string[] }>(`/api/integrations/bot/logs?lines=${lines}`),
};

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 Б";
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(value >= 10 || idx === 0 ? 0 : 1)} ${units[idx]}`;
}
