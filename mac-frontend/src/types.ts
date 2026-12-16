export type TunnelState = "disconnected" | "connecting" | "connected" | "error";

export interface TunnelStatus {
  server_id: string;
  state: TunnelState;
  local_port: number | null;
  remote_port: number;
  pid: number | null;
  agent_healthy: boolean;
  last_error: string | null;
}

export interface ServerItem {
  id: string;
  name: string;
  ssh_alias: string;
  host: string;
  domain: string;
  country_code?: string;
  country_flag?: string;
  agent_port: number;
  tags: string[];
  notes: string;
  created_at: string;
  updated_at: string;
  tunnel: TunnelStatus | null;
  client_sync?: {
    needs_sync: boolean;
    last_synced_at: string | null;
    last_error: string;
  } | null;
}

export interface ServerCreatePayload {
  name: string;
  ssh_alias: string;
  host?: string;
  domain?: string;
  country_code?: string;
  country_flag?: string;
  agent_port?: number;
  tags?: string[];
  notes?: string;
}

export interface ServerUpdatePayload {
  name?: string;
  ssh_alias?: string;
  host?: string;
  domain?: string;
  country_code?: string;
  country_flag?: string;
  agent_port?: number;
  tags?: string[];
  notes?: string;
}

export interface SSHHostEntry {
  alias: string;
  hostname: string;
  user: string;
  port: number;
  blocked?: boolean;
  blocked_reason?: string;
}

export interface PreflightReport {
  ssh_alias: string;
  reachable: boolean;
  os_pretty: string;
  virtualization: string;
  disk_root: string;
  docker_version: string;
  agent_running: boolean;
  error: string | null;
}

export interface SystemMetrics {
  cpu_percent: number;
  cpu_count: number;
  load_avg: number[];
  memory: {
    total_bytes: number;
    used_bytes: number;
    percent: number;
  };
  disk: {
    total_bytes: number;
    used_bytes: number;
    free_bytes: number;
    percent: number;
  };
  network: {
    bytes_sent: number;
    bytes_recv: number;
  };
  uptime_seconds: number;
}

export interface ServiceStatus {
  name: string;
  title: string;
  description: string;
  enabled: boolean;
  container_name: string;
  state: string;
  running: boolean;
  config_rendered: boolean;
  details: Record<string, unknown>;
}

export type ClientStatus = "active" | "disabled" | "expired" | "quota_exceeded";
export type ClientProtocol = "vless_xhttp" | "vless_vision" | "hysteria2" | "amneziawg";

export interface SyncWarning {
  server_id: string;
  server_name: string;
  warning: string;
}

export interface SyncServersResult {
  ok: boolean;
  synced_count: number;
  synced_servers: Array<{
    server_id: string;
    server_name: string;
    synced: number;
    active: number;
    published_subscriptions: number;
  }>;
  skipped_offline: string[];
  errors: Array<{ server_id?: string; server_name: string; error: string }>;
  /** Applied, but something on the node needs attention (e.g. a service container is missing). */
  warnings?: SyncWarning[];
}

export interface ClientRecord {
  id: string;
  name: string;
  tg_id: string | null;
  sub_token?: string;
  vless_uuid?: string;
  hysteria2_password?: string;
  use_warp: boolean;
  enabled_protocols?: ClientProtocol[];
  multi_server_enabled?: boolean;
  server_protocols?: Record<string, ClientProtocol[]>;
  max_devices?: number;
  enabled: boolean;
  status: ClientStatus;
  expires_at: string | null;
  days_left: number | null;
  traffic_limit_bytes: number;
  traffic_up_bytes: number;
  traffic_down_bytes: number;
  traffic_total_bytes: number;
  traffic_percent: number | null;
  last_seen_at: string | null;
  online: boolean;
  payment_note: string;
  notes: string;
  created_at: string;
  updated_at: string;
  sync?: SyncServersResult | null;
}

export interface ClientCreatePayload {
  name: string;
  tg_id?: string | null;
  duration_days?: number | null;
  traffic_limit_gb?: number;
  max_devices?: number;
  enabled_protocols?: ClientProtocol[];
  multi_server_enabled?: boolean;
  server_protocols?: Record<string, ClientProtocol[]>;
  payment_note?: string;
  notes?: string;
}

export interface ClientRenewPayload {
  add_days?: number | null;
  set_unlimited_time?: boolean;
  traffic_limit_gb?: number | null;
  reset_traffic?: boolean;
  enable_client?: boolean;
  payment_note?: string;
}

export type RoutingMode = "only_selected_via_vpn" | "all_except_direct";

export interface RoutingCategory {
  id: string;
  title: string;
  description: string;
  direction_hint: string;
  geosites: string[];
  geoips: string[];
  domains: string[];
}

export interface RoutingProfile {
  id: string;
  mode: RoutingMode;
  categories: string[];
  custom_vpn_domains: string[];
  custom_direct_domains: string[];
  updated_at: string;
}

export interface DoctorCheck {
  id: string;
  title: string;
  status: "ok" | "warn" | "fail";
  summary: string;
  recommendation: string;
  fix_action?: string;
  fix_label?: string;
}

export interface DoctorReport {
  overall: "ok" | "warn" | "fail";
  checks: DoctorCheck[];
}

export interface SubscriptionBundle {
  client_name: string;
  sub_url: string | null;
  included_servers?: string[];
  pending_publication?: string[];
  uris: string[];
  vless_uri: string | null;
  vless_vision_uri: string | null;
  hysteria2_uri: string | null;
  https_proxy_uri?: string | null;
  subscription_base64: string;
  subscription_userinfo_header: string;
  xkeen_04_outbounds_json: string;
  xkeen_05_routing_json: string;
  mihomo_yaml: string;
  happ_routing_deeplink: string;
  happ_import_hint: string;
  hiddify_import_hint: string;
}

export interface BackupItem {
  id: string;
  server_id: string;
  ssh_alias?: string;
  archive_path: string;
  filename: string;
  size_bytes: number;
  content_sha256?: string;
  catalog_version?: number;
  verified_at?: string | null;
  verify_error?: string;
  created_at: string;
}

export interface SniProbeResult {
  domain: string;
  ok: boolean;
  tls_version: string;
  alpn: string;
  rtt_ms: number | null;
  issuer: string;
  error: string;
}

export interface BbrStatus {
  enabled: boolean;
  current: string;
  available?: string[];
  default_qdisc: string;
}

export interface AmneziaWGProfile {
  client_name: string;
  awg_ip: string;
  filename: string;
  conf: string;
  enabled: boolean;
}

export type CascadeTransport = "vless_reality" | "amneziawg";
export type CascadeRoutingMode =
  | "all_except_ru"
  | "only_selected_via_cascade"
  | "all_via_cascade";

export interface CascadeItem {
  id: string;
  name: string;
  entry_server_id: string;
  exit_server_id: string;
  backup_exit_server_id: string | null;
  entry_server_name: string;
  exit_server_name: string;
  backup_exit_server_name: string;
  transport: CascadeTransport;
  mtu: number;
  failover_enabled: boolean;
  failover_timeout_sec: number;
  routing_mode: CascadeRoutingMode;
  routing_categories: string[];
  custom_cascade_domains: string[];
  custom_direct_domains: string[];
  service_routes?: Record<string, string>;
  publish_in_subscription: boolean;
  subscription_label: string;
  entry_failover_enabled: boolean;
  entry_failover_active: boolean;
  enabled: boolean;
  status: "draft" | "ready" | "active";
  created_at: string;
  updated_at: string;
}

export interface CascadeCreatePayload {
  name: string;
  entry_server_id: string;
  exit_server_id: string;
  backup_exit_server_id?: string | null;
  transport: CascadeTransport;
  mtu: number;
  failover_enabled: boolean;
  failover_timeout_sec: number;
  routing_mode: CascadeRoutingMode;
  routing_categories: string[];
  custom_cascade_domains: string[];
  custom_direct_domains: string[];
  service_routes?: Record<string, string>;
  publish_in_subscription?: boolean;
  subscription_label?: string;
  entry_failover_enabled?: boolean;
  enabled: boolean;
}

export interface SyncAllResult {
  ok: boolean;
  synced_count: number;
  synced_servers: {
    server_id: string;
    server_name: string;
    synced: number;
    active: number;
    published_subscriptions: number;
  }[];
  skipped_offline: string[];
  errors: { server_name: string; error: string }[];
  warnings?: SyncWarning[];
}

export interface KeeneticProfile {
  ssh_target: string;
  port: number;
  configs_dir: string;
  restart_command: "xkeen -restart" | "/opt/etc/init.d/S99xkeen restart" | "none";
  auto_backup: boolean;
}

export interface KeeneticTestResult {
  reachable: boolean;
  ssh_target: string;
  port: number;
  configs_dir_exists: boolean;
  xkeen_installed: boolean;
  active_core: "xray" | "mihomo" | "none";
  opt_disk: string;
  error: string | null;
}

export interface KeeneticPushResult {
  ok: boolean;
  pushed_files: string[];
  backup_dir: string | null;
  restart_output: string;
  error: string | null;
}

export interface ServerSecurityStatus {
  ssh_alias: string;
  reachable: boolean;
  ssh_ports: number[];
  password_auth: string;
  ufw_status: string;
  fail2ban_status: string;
  error: string | null;
}

export interface SshPortChangeResult {
  ok: boolean;
  rolled_back: boolean;
  old_port: number;
  new_port: number;
  keep_old_port?: boolean;
  message: string;
}

export interface BotIntegrationStatus {
  base_url: string;
  token_configured: boolean;
  token_source: "env" | "db" | "none";
  token_preview: string;
  clients_total: number;
  clients_with_tg: number;
  launchd_installed: boolean;
  endpoints: string[];
}

export interface BootstrapStep {
  id: string;
  title: string;
  status: "ok" | "skipped" | "fail";
  detail: string;
}

export interface BootstrapReport {
  ok: boolean;
  steps: BootstrapStep[];
  error: string | null;
}

export interface BootstrapServerPayload {
  install_agent: boolean;
  enable_bbr: boolean;
  configure_ufw: boolean;
  auto_connect: boolean;
  auto_deploy_stack: boolean;
  sync_clients: boolean;
  issue_tls_domain: string;
  tls_email: string;
}

export interface MacProbeResult {
  tcp_443_ok: boolean;
  tcp_443_rtt_ms: number | null;
  https_ok: boolean | null;
  https_status: number | null;
  https_rtt_ms: number | null;
  error: string | null;
}

export interface FleetIssue {
  id: string;
  severity: "warn" | "fail";
  title: string;
  description: string;
  fix_action: string;
  fix_label: string;
}

export interface FleetServiceBadge {
  name: string;
  title: string;
  enabled: boolean;
  running: boolean;
  state: string;
}

export interface FleetServerHealth {
  server_id: string;
  name: string;
  ssh_alias: string;
  host: string;
  domain: string;
  tunnel_state: string;
  overall: "ok" | "warn" | "fail" | "offline";
  summary_text: string;
  from_mac: MacProbeResult;
  cpu_percent: number | null;
  ram_percent: number | null;
  disk_percent: number | null;
  bbr_enabled: boolean | null;
  bbr_current: string;
  self_steal_active: boolean;
  utls_fingerprint: string;
  xhttp_path: string;
  services: FleetServiceBadge[];
  security: ServerSecurityStatus | null;
  doctor_checks: DoctorCheck[];
  issues: FleetIssue[];
}

export interface FleetHealthReport {
  checked_at: string;
  summary: {
    total: number;
    ok: number;
    warn: number;
    fail: number;
    offline: number;
  };
  servers: FleetServerHealth[];
}

export interface DecoyPresetInfo {
  id: string;
  title: string;
  description: string;
}

export interface ServerDecoyState {
  presets: DecoyPresetInfo[];
  current_template: string;
  resolved_template: string;
  has_custom_html: boolean;
}

export type UnifiedDecoyMode = "none" | "clone" | "new";

export interface UnifiedDecoyConfig {
  mode: UnifiedDecoyMode;
  source_server_id: string;
  template: string;
  has_custom_html: boolean;
}

export interface UnifiedCertificateStatus {
  server_id: string;
  server_name: string;
  state: "issued" | "missing" | "offline" | "unknown";
  expires_in_days: number | null;
  error?: string;
}

export interface SubscriptionSettings {
  unified_domain: string;
  tls_email: string;
  decoy: UnifiedDecoyConfig;
  certificates: UnifiedCertificateStatus[];
  multi_server_ids?: string[] | null;
}

export interface UnifiedTlsResult {
  requested: boolean;
  issued: {
    server_id: string;
    server_name: string;
    expires_in_days: number | null;
    already: boolean;
  }[];
  failed: { server_id: string; server_name: string; error: string }[];
  skipped_offline: string[];
}

export interface UnifiedDecoyPayload {
  mode: UnifiedDecoyMode;
  source_server_id: string;
  template: string;
  custom_html: string;
}

export interface UnifiedDecoyResult {
  active: boolean;
  applied: string[];
  unchanged: string[];
  failed: { server_id: string; server_name: string; error: string }[];
  skipped_offline: string[];
  error?: string;
  config: UnifiedDecoyConfig;
}

export interface WatchdogSettingsPublic {
  auto_connect_on_startup: boolean;
  auto_reconnect: boolean;
  alerts_enabled: boolean;
  macos_notifications: boolean;
  telegram_enabled: boolean;
  telegram_token_configured: boolean;
  telegram_token_preview: string;
  telegram_chat_id: string;
  check_interval_seconds: number;
}

export interface WatchdogAlertEvent {
  id: string;
  timestamp: string;
  server_id: string;
  server_name: string;
  level: "fail" | "warn" | "recovered" | "info";
  title: string;
  detail: string;
}

export interface WatchdogStatus {
  running: boolean;
  last_check_at: string | null;
  reconnect_count: number;
  settings: WatchdogSettingsPublic;
  recent_events: WatchdogAlertEvent[];
}

export type JobStepStatus = "pending" | "running" | "ok" | "fail" | "skipped";

export interface JobStep {
  id: string;
  title: string;
  status: JobStepStatus;
  detail: string;
}

export interface InstallJobStatus {
  job_id: string;
  server_id: string;
  server_name: string;
  ssh_alias: string;
  status: "running" | "done" | "error";
  progress: number;
  current_step_title: string;
  steps: JobStep[];
  logs: string[];
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export type BotDeploymentMode = "local" | "vps";

export interface BotRuntimeStatus {
  state: "running" | "stopped" | "error";
  deployment_mode: BotDeploymentMode;
  active_mode: BotDeploymentMode;
  server_id: string | null;
  server_name: string | null;
  bot_token_configured: boolean;
  bot_token_preview: string;
  admin_tg_ids: string;
  brand_name: string;
  support_contact: string;
  pid: number | null;
  reverse_tunnel_active: boolean;
  container_running?: boolean | null;
  container_detail?: string;
  bot_api_ready?: boolean;
  started_at: string | null;
  last_error: string | null;
}

export interface BotConfigPayload {
  deployment_mode: BotDeploymentMode;
  server_id?: string | null;
  bot_token?: string | null;
  admin_tg_ids: string;
  brand_name: string;
  support_contact: string;
}
