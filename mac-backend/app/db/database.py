from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS servers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    ssh_alias TEXT NOT NULL UNIQUE,
    host TEXT DEFAULT '',
    domain TEXT DEFAULT '',
    agent_port INTEGER NOT NULL DEFAULT 7777,
    tags_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clients (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    tg_id TEXT UNIQUE,
    sub_token TEXT NOT NULL UNIQUE,
    vless_uuid TEXT NOT NULL,
    hysteria2_password TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    expires_at TEXT,
    traffic_limit_bytes INTEGER NOT NULL DEFAULT 0,
    traffic_up_bytes INTEGER NOT NULL DEFAULT 0,
    traffic_down_bytes INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT,
    online INTEGER NOT NULL DEFAULT 0,
    payment_note TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS renewal_log (
    id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    delta_days INTEGER,
    new_expires_at TEXT,
    traffic_limit_bytes INTEGER NOT NULL DEFAULT 0,
    payment_note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS client_usage_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id TEXT NOT NULL,
    server_id TEXT,
    up_bytes INTEGER NOT NULL DEFAULT 0,
    down_bytes INTEGER NOT NULL DEFAULT 0,
    sampled_at TEXT NOT NULL,
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_usage_samples_sampled_at
    ON client_usage_samples (sampled_at);
CREATE INDEX IF NOT EXISTS idx_usage_samples_client_ts
    ON client_usage_samples (client_id, sampled_at);

CREATE TABLE IF NOT EXISTS client_server_usage (
    client_id TEXT NOT NULL,
    server_id TEXT NOT NULL,
    traffic_reset_epoch INTEGER NOT NULL DEFAULT 0,
    up_bytes INTEGER NOT NULL DEFAULT 0,
    down_bytes INTEGER NOT NULL DEFAULT 0,
    online INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_id, server_id),
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS server_client_sync_state (
    server_id TEXT PRIMARY KEY,
    applied_fingerprint TEXT NOT NULL DEFAULT '',
    applied_active_ids_json TEXT NOT NULL DEFAULT '[]',
    applied_revision INTEGER NOT NULL DEFAULT 0,
    last_synced_at TEXT,
    last_error TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS routing_profiles (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT 'only_selected_via_vpn',
    categories_json TEXT NOT NULL DEFAULT '["ru-blocked","youtube","meta","discord","ai"]',
    custom_vpn_domains_json TEXT NOT NULL DEFAULT '[]',
    custom_direct_domains_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backups (
    id TEXT PRIMARY KEY,
    server_id TEXT NOT NULL,
    ssh_alias TEXT NOT NULL DEFAULT '',
    archive_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    content_sha256 TEXT NOT NULL DEFAULT '',
    catalog_version INTEGER NOT NULL DEFAULT 1,
    verified_at TEXT,
    verify_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cascades (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    entry_server_id TEXT NOT NULL,
    exit_server_id TEXT NOT NULL,
    backup_exit_server_id TEXT,
    transport TEXT NOT NULL DEFAULT 'vless_reality',
    mtu INTEGER NOT NULL DEFAULT 1280,
    failover_enabled INTEGER NOT NULL DEFAULT 1,
    failover_timeout_sec INTEGER NOT NULL DEFAULT 15,
    routing_mode TEXT NOT NULL DEFAULT 'all_except_ru',
    routing_categories_json TEXT NOT NULL DEFAULT '["ru-blocked","youtube","meta","discord","ai"]',
    custom_cascade_domains_json TEXT NOT NULL DEFAULT '[]',
    custom_direct_domains_json TEXT NOT NULL DEFAULT '[]',
    service_routes_json TEXT NOT NULL DEFAULT '{}',
    publish_in_subscription INTEGER NOT NULL DEFAULT 0,
    subscription_label TEXT NOT NULL DEFAULT '',
    entry_failover_enabled INTEGER NOT NULL DEFAULT 1,
    entry_failover_active INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (entry_server_id) REFERENCES servers(id) ON DELETE CASCADE,
    FOREIGN KEY (exit_server_id) REFERENCES servers(id) ON DELETE CASCADE,
    FOREIGN KEY (backup_exit_server_id) REFERENCES servers(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS pending_remote_cleanups (
    id TEXT PRIMARY KEY,
    server_id TEXT NOT NULL,
    action TEXT NOT NULL,
    last_error TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (server_id, action)
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._harden_permissions(self.db_path.parent, 0o700)
        self._init_schema()
        self._harden_db_files()

    @staticmethod
    def _harden_permissions(path: Path, mode: int) -> None:
        try:
            if path.exists():
                os.chmod(path, mode)
        except OSError:
            pass

    def _harden_db_files(self) -> None:
        self._harden_permissions(self.db_path, 0o600)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{self.db_path}{suffix}")
            self._harden_permissions(sidecar, 0o600)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _detach_backup_catalog(self) -> None:
        """Keep archive rows after a server card is deleted, and record a hash."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            exists = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'backups'"
            ).fetchone()
            if not exists:
                return
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(backups)")}
            fks = list(conn.execute("PRAGMA foreign_key_list(backups)"))
            needed = {"ssh_alias", "content_sha256", "catalog_version", "verified_at", "verify_error"}
            if not fks and needed <= cols:
                return
            conn.execute("ALTER TABLE backups RENAME TO backups_legacy")
            conn.execute(
                """
                CREATE TABLE backups (
                    id TEXT PRIMARY KEY,
                    server_id TEXT NOT NULL,
                    ssh_alias TEXT NOT NULL DEFAULT '',
                    archive_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    catalog_version INTEGER NOT NULL DEFAULT 1,
                    verified_at TEXT,
                    verify_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO backups (id, server_id, archive_path, size_bytes, created_at)
                SELECT id, server_id, archive_path, size_bytes, created_at FROM backups_legacy
                """
            )
            conn.execute("DROP TABLE backups_legacy")
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        self._detach_backup_catalog()
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)
            server_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(servers)").fetchall()
            }
            if "country_code" not in server_cols:
                conn.execute(
                    "ALTER TABLE servers ADD COLUMN country_code TEXT NOT NULL DEFAULT ''"
                )
            if "country_flag" not in server_cols:
                conn.execute(
                    "ALTER TABLE servers ADD COLUMN country_flag TEXT NOT NULL DEFAULT ''"
                )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(clients)").fetchall()
            }
            if "use_warp" not in cols:
                conn.execute(
                    "ALTER TABLE clients ADD COLUMN use_warp INTEGER NOT NULL DEFAULT 0"
                )
            if "max_devices" not in cols:
                conn.execute(
                    "ALTER TABLE clients ADD COLUMN max_devices INTEGER NOT NULL DEFAULT 0"
                )
            if "traffic_reset_epoch" not in cols:
                conn.execute(
                    "ALTER TABLE clients ADD COLUMN traffic_reset_epoch INTEGER NOT NULL DEFAULT 0"
                )
            if "enabled_protocols_json" not in cols:
                conn.execute(
                    "ALTER TABLE clients ADD COLUMN enabled_protocols_json TEXT NOT NULL DEFAULT '[\"vless_xhttp\",\"vless_vision\",\"hysteria2\",\"amneziawg\"]'"
                )
            if "multi_server_enabled" not in cols:
                conn.execute(
                    "ALTER TABLE clients ADD COLUMN multi_server_enabled INTEGER NOT NULL DEFAULT 1"
                )
            if "server_protocols_json" not in cols:
                conn.execute(
                    "ALTER TABLE clients ADD COLUMN server_protocols_json TEXT NOT NULL DEFAULT '{}'"
                )
            cascade_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(cascades)").fetchall()
            }
            if "service_routes_json" not in cascade_cols:
                conn.execute(
                    "ALTER TABLE cascades ADD COLUMN service_routes_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "publish_in_subscription" not in cascade_cols:
                conn.execute(
                    "ALTER TABLE cascades ADD COLUMN publish_in_subscription INTEGER NOT NULL DEFAULT 0"
                )
            if "subscription_label" not in cascade_cols:
                conn.execute(
                    "ALTER TABLE cascades ADD COLUMN subscription_label TEXT NOT NULL DEFAULT ''"
                )
            if "entry_failover_enabled" not in cascade_cols:
                conn.execute(
                    "ALTER TABLE cascades ADD COLUMN entry_failover_enabled INTEGER NOT NULL DEFAULT 1"
                )
            if "entry_failover_active" not in cascade_cols:
                conn.execute(
                    "ALTER TABLE cascades ADD COLUMN entry_failover_active INTEGER NOT NULL DEFAULT 0"
                )
            sync_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(server_client_sync_state)").fetchall()
            }
            if "applied_revision" not in sync_cols:
                conn.execute(
                    "ALTER TABLE server_client_sync_state ADD COLUMN applied_revision INTEGER NOT NULL DEFAULT 0"
                )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
