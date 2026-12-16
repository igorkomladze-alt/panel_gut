from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .database import Database
from .models import (
    ALL_CLIENT_PROTOCOLS,
    BackupRead,
    CascadeCreate,
    CascadeRead,
    CascadeUpdate,
    ClientCreate,
    ClientProtocolLiteral,
    ClientRead,
    ClientRenewRequest,
    ClientStatusLiteral,
    ClientUpdate,
    RenewalLogRead,
    RoutingProfileRead,
    RoutingProfileUpdate,
    ServerCreate,
    ServerRead,
    ServerUpdate,
)

GIB = 1024**3


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class ServerAlreadyExistsError(ValueError):
    pass


class ClientAlreadyExistsError(ValueError):
    pass


class ServerRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row_to_server(row: sqlite3.Row) -> ServerRead:
        keys = row.keys()
        return ServerRead(
            id=row["id"],
            name=row["name"],
            ssh_alias=row["ssh_alias"],
            host=row["host"] or "",
            domain=row["domain"] or "",
            country_code=(row["country_code"] or "") if "country_code" in keys else "",
            country_flag=(row["country_flag"] or "") if "country_flag" in keys else "",
            agent_port=int(row["agent_port"]),
            tags=json.loads(row["tags_json"] or "[]"),
            notes=row["notes"] or "",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_servers(self) -> list[ServerRead]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM servers ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_server(r) for r in rows]

    def get_server(self, server_id: str) -> ServerRead | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM servers WHERE id = ?",
                (server_id,),
            ).fetchone()
        return self._row_to_server(row) if row else None

    def create_server(self, payload: ServerCreate) -> ServerRead:
        server_id = uuid.uuid4().hex[:12]
        now = _utc_iso()
        tags_json = json.dumps(payload.tags, ensure_ascii=False)
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO servers (
                        id, name, ssh_alias, host, domain, country_code, country_flag,
                        agent_port, tags_json, notes, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        server_id,
                        payload.name.strip(),
                        payload.ssh_alias,
                        payload.host.strip(),
                        payload.domain.strip(),
                        payload.country_code.strip().upper(),
                        payload.country_flag.strip(),
                        payload.agent_port,
                        tags_json,
                        payload.notes.strip(),
                        now,
                        now,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ServerAlreadyExistsError(
                f"Сервер с SSH-алиасом '{payload.ssh_alias}' уже добавлен"
            ) from exc

        created = self.get_server(server_id)
        assert created is not None
        return created

    def update_server(self, server_id: str, payload: ServerUpdate) -> ServerRead | None:
        existing = self.get_server(server_id)
        if not existing:
            return None

        updates = {
            "name": payload.name.strip() if payload.name is not None else existing.name,
            "ssh_alias": payload.ssh_alias if payload.ssh_alias is not None else existing.ssh_alias,
            "host": payload.host.strip() if payload.host is not None else existing.host,
            "domain": payload.domain.strip() if payload.domain is not None else existing.domain,
            "country_code": (
                payload.country_code.strip().upper()
                if payload.country_code is not None
                else existing.country_code
            ),
            "country_flag": (
                payload.country_flag.strip()
                if payload.country_flag is not None
                else existing.country_flag
            ),
            "agent_port": payload.agent_port if payload.agent_port is not None else existing.agent_port,
            "tags_json": json.dumps(
                payload.tags if payload.tags is not None else existing.tags,
                ensure_ascii=False,
            ),
            "notes": payload.notes.strip() if payload.notes is not None else existing.notes,
            "updated_at": _utc_iso(),
        }
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    UPDATE servers
                    SET name = ?, ssh_alias = ?, host = ?, domain = ?,
                        country_code = ?, country_flag = ?,
                        agent_port = ?, tags_json = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        updates["name"],
                        updates["ssh_alias"],
                        updates["host"],
                        updates["domain"],
                        updates["country_code"],
                        updates["country_flag"],
                        updates["agent_port"],
                        updates["tags_json"],
                        updates["notes"],
                        updates["updated_at"],
                        server_id,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ServerAlreadyExistsError(
                f"Сервер с SSH-алиасом '{updates['ssh_alias']}' уже существует"
            ) from exc
        return self.get_server(server_id)

    def delete_server(self, server_id: str) -> bool:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM server_client_sync_state WHERE server_id = ?", (server_id,))
            conn.execute("DELETE FROM client_server_usage WHERE server_id = ?", (server_id,))
            cur = conn.execute("DELETE FROM servers WHERE id = ?", (server_id,))
            return cur.rowcount > 0


class ClientRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row_to_client(row: sqlite3.Row) -> ClientRead:
        now = _utc_now()
        enabled = bool(row["enabled"])
        expires_at = row["expires_at"]
        expires_dt = _parse_iso(expires_at)
        days_left: int | None = None
        if expires_dt is not None:
            delta = expires_dt - now
            days_left = max(0, int(delta.total_seconds() // 86400)) if delta.total_seconds() > 0 else 0

        up_bytes = int(row["traffic_up_bytes"] or 0)
        down_bytes = int(row["traffic_down_bytes"] or 0)
        total_bytes = up_bytes + down_bytes
        limit_bytes = int(row["traffic_limit_bytes"] or 0)
        traffic_percent: float | None = None
        if limit_bytes > 0:
            traffic_percent = round(min(100.0, (total_bytes / limit_bytes) * 100.0), 1)

        status: ClientStatusLiteral = "active"
        if not enabled:
            status = "disabled"
        elif expires_dt is not None and expires_dt <= now:
            status = "expired"
        elif limit_bytes > 0 and total_bytes >= limit_bytes:
            status = "quota_exceeded"

        valid_proto_set = set(ALL_CLIENT_PROTOCOLS)
        raw_protos: list[ClientProtocolLiteral] = list(ALL_CLIENT_PROTOCOLS)
        if "enabled_protocols_json" in row.keys() and row["enabled_protocols_json"]:
            try:
                parsed = json.loads(row["enabled_protocols_json"])
                if isinstance(parsed, list):
                    raw_protos = [p for p in parsed if p in valid_proto_set]
            except (ValueError, TypeError):
                pass
        multi_server_enabled = (
            bool(row["multi_server_enabled"])
            if "multi_server_enabled" in row.keys() and row["multi_server_enabled"] is not None
            else True
        )
        server_protocols: dict[str, list[ClientProtocolLiteral]] = {}
        if "server_protocols_json" in row.keys() and row["server_protocols_json"]:
            try:
                parsed_map = json.loads(row["server_protocols_json"])
                if isinstance(parsed_map, dict):
                    for sid, plist in parsed_map.items():
                        if isinstance(sid, str) and isinstance(plist, list):
                            server_protocols[sid] = [p for p in plist if p in valid_proto_set]
            except (ValueError, TypeError):
                pass

        return ClientRead(
            id=row["id"],
            name=row["name"],
            tg_id=row["tg_id"],
            sub_token=row["sub_token"],
            vless_uuid=row["vless_uuid"],
            hysteria2_password=row["hysteria2_password"],
            use_warp=bool(row["use_warp"]),
            enabled_protocols=raw_protos,
            multi_server_enabled=multi_server_enabled,
            server_protocols=server_protocols,
            max_devices=int(row["max_devices"] or 0),
            enabled=enabled,
            status=status,
            expires_at=expires_at,
            days_left=days_left,
            traffic_limit_bytes=limit_bytes,
            traffic_up_bytes=up_bytes,
            traffic_down_bytes=down_bytes,
            traffic_total_bytes=total_bytes,
            traffic_percent=traffic_percent,
            traffic_reset_epoch=int(row["traffic_reset_epoch"] or 0) if "traffic_reset_epoch" in row.keys() else 0,
            last_seen_at=row["last_seen_at"],
            online=bool(row["online"]),
            payment_note=row["payment_note"] or "",
            notes=row["notes"] or "",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_clients(self) -> list[ClientRead]:
        with self.db.connection() as conn:
            rows = conn.execute("SELECT * FROM clients ORDER BY created_at DESC").fetchall()
        return [self._row_to_client(r) for r in rows]

    def get_client(self, client_id: str) -> ClientRead | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
        return self._row_to_client(row) if row else None

    def get_client_by_tg_id(self, tg_id: str) -> ClientRead | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM clients WHERE tg_id = ?", (str(tg_id),)).fetchone()
        return self._row_to_client(row) if row else None

    def list_expiring(self, within_days: int = 3) -> list[ClientRead]:
        now = _utc_now()
        horizon = now + timedelta(days=within_days)
        result: list[ClientRead] = []
        for client in self.list_clients():
            exp = _parse_iso(client.expires_at)
            if client.enabled and exp is not None and now <= exp <= horizon:
                result.append(client)
        return result

    def create_client(self, payload: ClientCreate) -> ClientRead:
        client_id = uuid.uuid4().hex[:12]
        now = _utc_now()
        now_iso = _utc_iso(now)
        expires_at: str | None = None
        if payload.duration_days and payload.duration_days > 0:
            expires_at = _utc_iso(now + timedelta(days=payload.duration_days))

        limit_bytes = int(payload.traffic_limit_gb * GIB) if payload.traffic_limit_gb > 0 else 0
        tg_id = payload.tg_id.strip() if payload.tg_id and payload.tg_id.strip() else None

        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO clients (
                        id, name, tg_id, sub_token, vless_uuid, hysteria2_password,
                        use_warp, enabled_protocols_json, multi_server_enabled, server_protocols_json,
                        max_devices, enabled, expires_at, traffic_limit_bytes,
                        traffic_up_bytes, traffic_down_bytes,
                        last_seen_at, online, payment_note, notes, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 0, 0, NULL, 0, ?, ?, ?, ?)
                    """,
                    (
                        client_id,
                        payload.name.strip(),
                        tg_id,
                        secrets.token_urlsafe(18),
                        str(uuid.uuid4()),
                        secrets.token_urlsafe(16),
                        int(payload.use_warp),
                        json.dumps(list(dict.fromkeys(payload.enabled_protocols)), ensure_ascii=False),
                        int(payload.multi_server_enabled),
                        json.dumps(
                            {k: list(dict.fromkeys(v)) for k, v in payload.server_protocols.items()},
                            ensure_ascii=False,
                        ),
                        int(payload.max_devices),
                        expires_at,
                        limit_bytes,
                        payload.payment_note.strip(),
                        payload.notes.strip(),
                        now_iso,
                        now_iso,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ClientAlreadyExistsError(
                f"Клиент с именем '{payload.name}' или tg_id '{tg_id}' уже существует"
            ) from exc

        created = self.get_client(client_id)
        assert created is not None
        return created

    def update_client(self, client_id: str, payload: ClientUpdate) -> ClientRead | None:
        existing = self.get_client(client_id)
        if not existing:
            return None

        name = payload.name.strip() if payload.name is not None else existing.name
        tg_id = (
            (payload.tg_id.strip() or None) if payload.tg_id is not None else existing.tg_id
        )
        enabled = int(payload.enabled if payload.enabled is not None else existing.enabled)
        use_warp = int(payload.use_warp if payload.use_warp is not None else existing.use_warp)
        enabled_protocols = (
            list(dict.fromkeys(payload.enabled_protocols))
            if payload.enabled_protocols is not None
            else existing.enabled_protocols
        )
        multi_server_enabled = int(
            payload.multi_server_enabled
            if payload.multi_server_enabled is not None
            else existing.multi_server_enabled
        )
        server_protocols = (
            {k: list(dict.fromkeys(v)) for k, v in payload.server_protocols.items()}
            if payload.server_protocols is not None
            else existing.server_protocols
        )
        max_devices = int(
            payload.max_devices if payload.max_devices is not None else existing.max_devices
        )
        expires_at = payload.expires_at if payload.expires_at is not None else existing.expires_at
        limit_bytes = (
            int(payload.traffic_limit_gb * GIB)
            if payload.traffic_limit_gb is not None
            else existing.traffic_limit_bytes
        )
        payment_note = (
            payload.payment_note.strip()
            if payload.payment_note is not None
            else existing.payment_note
        )
        notes = payload.notes.strip() if payload.notes is not None else existing.notes

        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    UPDATE clients
                    SET name = ?, tg_id = ?, enabled = ?, use_warp = ?,
                        enabled_protocols_json = ?, multi_server_enabled = ?, server_protocols_json = ?,
                        max_devices = ?, expires_at = ?,
                        traffic_limit_bytes = ?, payment_note = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name,
                        tg_id,
                        enabled,
                        use_warp,
                        json.dumps(enabled_protocols, ensure_ascii=False),
                        multi_server_enabled,
                        json.dumps(server_protocols, ensure_ascii=False),
                        max_devices,
                        expires_at,
                        limit_bytes,
                        payment_note,
                        notes,
                        _utc_iso(),
                        client_id,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ClientAlreadyExistsError("Конфликт уникального имени или tg_id") from exc

        return self.get_client(client_id)

    def renew_client(self, client_id: str, payload: ClientRenewRequest) -> ClientRead | None:
        existing = self.get_client(client_id)
        if not existing:
            return None

        now = _utc_now()
        new_expires_at = existing.expires_at
        if payload.set_unlimited_time:
            new_expires_at = None
        elif payload.add_days:
            current_exp = _parse_iso(existing.expires_at)
            base_dt = current_exp if (current_exp and current_exp > now) else now
            new_expires_at = _utc_iso(base_dt + timedelta(days=payload.add_days))

        new_limit_bytes = (
            int(payload.traffic_limit_gb * GIB)
            if payload.traffic_limit_gb is not None
            else existing.traffic_limit_bytes
        )
        new_up = 0 if payload.reset_traffic else existing.traffic_up_bytes
        new_down = 0 if payload.reset_traffic else existing.traffic_down_bytes
        new_reset_epoch = (
            existing.traffic_reset_epoch + 1 if payload.reset_traffic else existing.traffic_reset_epoch
        )
        new_enabled = 1 if payload.enable_client else int(existing.enabled)
        note = payload.payment_note.strip() or existing.payment_note
        now_iso = _utc_iso(now)

        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE clients
                SET enabled = ?, expires_at = ?, traffic_limit_bytes = ?,
                    traffic_up_bytes = ?, traffic_down_bytes = ?,
                    traffic_reset_epoch = ?,
                    payment_note = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_enabled,
                    new_expires_at,
                    new_limit_bytes,
                    new_up,
                    new_down,
                    new_reset_epoch,
                    note,
                    now_iso,
                    client_id,
                ),
            )
            if payload.reset_traffic:
                conn.execute(
                    "DELETE FROM client_server_usage WHERE client_id = ?",
                    (client_id,),
                )
            conn.execute(
                """
                INSERT INTO renewal_log (
                    id, client_id, delta_days, new_expires_at,
                    traffic_limit_bytes, payment_note, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex[:12],
                    client_id,
                    None if payload.set_unlimited_time else payload.add_days,
                    new_expires_at,
                    new_limit_bytes,
                    payload.payment_note.strip(),
                    now_iso,
                ),
            )
        return self.get_client(client_id)

    def list_renewals(self, client_id: str) -> list[RenewalLogRead]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM renewal_log WHERE client_id = ? ORDER BY created_at DESC LIMIT 50",
                (client_id,),
            ).fetchall()
        return [
            RenewalLogRead(
                id=r["id"],
                client_id=r["client_id"],
                delta_days=r["delta_days"],
                new_expires_at=r["new_expires_at"],
                traffic_limit_bytes=int(r["traffic_limit_bytes"] or 0),
                payment_note=r["payment_note"] or "",
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_server_usage(self, client_id: str, server_id: str | None) -> tuple[int, int]:
        if not server_id:
            return (0, 0)
        existing = self.get_client(client_id)
        if not existing:
            return (0, 0)
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT up_bytes, down_bytes, traffic_reset_epoch
                FROM client_server_usage
                WHERE client_id = ? AND server_id = ?
                """,
                (client_id, server_id),
            ).fetchone()
        if not row or int(row["traffic_reset_epoch"] or 0) != existing.traffic_reset_epoch:
            return (0, 0)
        return (int(row["up_bytes"] or 0), int(row["down_bytes"] or 0))

    def clear_server_online(self, server_id: str) -> None:
        now_iso = _utc_iso()
        with self.db.connection() as conn:
            affected = conn.execute(
                "SELECT DISTINCT client_id FROM client_server_usage WHERE server_id = ? AND online = 1",
                (server_id,),
            ).fetchall()
            conn.execute(
                "UPDATE client_server_usage SET online = 0, updated_at = ? WHERE server_id = ?",
                (now_iso, server_id),
            )
            for r in affected:
                cid = r["client_id"]
                agg = conn.execute(
                    "SELECT COALESCE(MAX(online), 0) AS any_online FROM client_server_usage WHERE client_id = ?",
                    (cid,),
                ).fetchone()
                any_online = int(agg["any_online"] or 0) if agg else 0
                conn.execute(
                    "UPDATE clients SET online = ?, updated_at = ? WHERE id = ?",
                    (any_online, now_iso, cid),
                )

    def compute_desired_sync_state(self) -> tuple[str, list[str]]:
        clients = self.list_clients()
        snapshot = sorted(
            [
                {
                    "id": c.id,
                    "name": c.name,
                    "sub_token": c.sub_token,
                    "vless_uuid": c.vless_uuid,
                    "hysteria2_password": c.hysteria2_password,
                    "use_warp": c.use_warp,
                    "enabled_protocols": list(c.enabled_protocols),
                    "server_protocols": {k: list(v) for k, v in sorted(c.server_protocols.items())},
                    "max_devices": c.max_devices,
                    "enabled": c.enabled,
                    "status": c.status,
                    "expires_at": c.expires_at,
                    "traffic_limit_bytes": c.traffic_limit_bytes,
                    "traffic_reset_epoch": c.traffic_reset_epoch,
                }
                for c in clients
            ],
            key=lambda item: item["id"],
        )
        canonical = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        active_ids = sorted(c.id for c in clients if c.status == "active")
        return fingerprint, active_ids

    def compute_runtime_config_signature(self) -> str:
        """Hash of active clients' fields that actually change Xray/Hysteria2/AWG configs."""
        active = sorted(
            [
                {
                    "id": c.id,
                    "name": c.name,
                    "vless_uuid": c.vless_uuid,
                    "hysteria2_password": c.hysteria2_password,
                    "use_warp": bool(c.use_warp),
                    "enabled_protocols": list(c.enabled_protocols),
                    "server_protocols": {k: list(v) for k, v in sorted(c.server_protocols.items())},
                }
                for c in self.list_clients()
                if c.enabled and c.status == "active"
            ],
            key=lambda item: item["id"],
        )
        canonical = json.dumps(active, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get_server_sync_state(self, server_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM server_client_sync_state WHERE server_id = ?",
                (server_id,),
            ).fetchone()
        if not row:
            return None
        try:
            active_ids = json.loads(row["applied_active_ids_json"] or "[]")
        except json.JSONDecodeError:
            active_ids = []
        return {
            "server_id": row["server_id"],
            "applied_fingerprint": row["applied_fingerprint"] or "",
            "applied_active_ids": active_ids,
            "applied_revision": int(row["applied_revision"] or 0),
            "last_synced_at": row["last_synced_at"],
            "last_error": row["last_error"] or "",
        }

    def current_client_revision(self) -> int:
        """Monotonic number of the desired client catalog. Same catalog keeps the same number."""
        fingerprint, _ = self.compute_desired_sync_state()
        key = "client_catalog_revision"
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (key,),
            ).fetchone()
            saved: dict[str, Any] = {}
            if row:
                try:
                    loaded = json.loads(row["value_json"])
                    if isinstance(loaded, dict):
                        saved = loaded
                except json.JSONDecodeError:
                    saved = {}
            revision = int(saved.get("revision") or 0)
            if saved.get("fingerprint") != fingerprint:
                revision += 1
                now = _utc_iso()
                payload = json.dumps(
                    {"revision": revision, "fingerprint": fingerprint},
                    ensure_ascii=False,
                )
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (key, payload, now),
                )
            return revision

    def needs_server_sync(self, server_id: str) -> bool:
        desired_fp, _ = self.compute_desired_sync_state()
        st = self.get_server_sync_state(server_id)
        if not st:
            return True
        if st["applied_fingerprint"] != desired_fp:
            return True
        return bool(st["last_error"])

    def mark_server_synced(
        self,
        server_id: str,
        fingerprint: str | None = None,
        active_ids: list[str] | None = None,
        revision: int | None = None,
    ) -> None:
        if fingerprint is None or active_ids is None:
            fingerprint, active_ids = self.compute_desired_sync_state()
        now_iso = _utc_iso()
        applied_revision = int(revision or 0)
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO server_client_sync_state (
                    server_id, applied_fingerprint, applied_active_ids_json,
                    applied_revision, last_synced_at, last_error
                )
                VALUES (?, ?, ?, ?, ?, '')
                ON CONFLICT(server_id) DO UPDATE SET
                    applied_fingerprint = excluded.applied_fingerprint,
                    applied_active_ids_json = excluded.applied_active_ids_json,
                    applied_revision = excluded.applied_revision,
                    last_synced_at = excluded.last_synced_at,
                    last_error = ''
                """,
                (
                    server_id,
                    fingerprint,
                    json.dumps(sorted(active_ids)),
                    applied_revision,
                    now_iso,
                ),
            )

    def mark_server_sync_error(self, server_id: str, error: str) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO server_client_sync_state (
                    server_id, applied_fingerprint, applied_active_ids_json, last_synced_at, last_error
                )
                VALUES (?, '', '[]', NULL, ?)
                ON CONFLICT(server_id) DO UPDATE SET
                    last_error = excluded.last_error
                """,
                (server_id, (error or "").strip()),
            )

    def record_usage(
        self,
        client_id: str,
        up_bytes: int,
        down_bytes: int,
        online: bool,
        server_id: str | None = None,
    ) -> ClientRead | None:
        existing = self.get_client(client_id)
        if not existing:
            return None
        now_iso = _utc_iso()
        effective_server_id = server_id or "__default__"
        incoming_up = max(0, int(up_bytes))
        incoming_down = max(0, int(down_bytes))
        epoch = existing.traffic_reset_epoch

        with self.db.connection() as conn:
            prev_row = conn.execute(
                """
                SELECT up_bytes, down_bytes, traffic_reset_epoch, last_seen_at
                FROM client_server_usage
                WHERE client_id = ? AND server_id = ?
                """,
                (client_id, effective_server_id),
            ).fetchone()

            if prev_row and int(prev_row["traffic_reset_epoch"] or 0) == epoch:
                srv_up = max(int(prev_row["up_bytes"] or 0), incoming_up)
                srv_down = max(int(prev_row["down_bytes"] or 0), incoming_down)
                srv_last_seen = now_iso if online else prev_row["last_seen_at"]
            else:
                srv_up = incoming_up
                srv_down = incoming_down
                srv_last_seen = now_iso if online else None

            conn.execute(
                """
                INSERT INTO client_server_usage (
                    client_id, server_id, traffic_reset_epoch, up_bytes, down_bytes,
                    online, last_seen_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(client_id, server_id) DO UPDATE SET
                    traffic_reset_epoch = excluded.traffic_reset_epoch,
                    up_bytes = excluded.up_bytes,
                    down_bytes = excluded.down_bytes,
                    online = excluded.online,
                    last_seen_at = excluded.last_seen_at,
                    updated_at = excluded.updated_at
                """,
                (
                    client_id,
                    effective_server_id,
                    epoch,
                    srv_up,
                    srv_down,
                    int(online),
                    srv_last_seen,
                    now_iso,
                ),
            )

            agg = conn.execute(
                """
                SELECT
                    COALESCE(SUM(up_bytes), 0) AS total_up,
                    COALESCE(SUM(down_bytes), 0) AS total_down,
                    COALESCE(MAX(online), 0) AS any_online,
                    MAX(last_seen_at) AS latest_seen
                FROM client_server_usage
                WHERE client_id = ? AND traffic_reset_epoch = ?
                """,
                (client_id, epoch),
            ).fetchone()

            total_up = int(agg["total_up"] or 0) if agg else srv_up
            total_down = int(agg["total_down"] or 0) if agg else srv_down
            any_online = bool(int(agg["any_online"] or 0)) if agg else online
            latest_seen = (agg["latest_seen"] if agg else None) or existing.last_seen_at
            if existing.last_seen_at and latest_seen and existing.last_seen_at > latest_seen:
                latest_seen = existing.last_seen_at

            conn.execute(
                """
                UPDATE clients
                SET traffic_up_bytes = ?, traffic_down_bytes = ?,
                    online = ?, last_seen_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (total_up, total_down, int(any_online), latest_seen, now_iso, client_id),
            )
            conn.execute(
                """
                INSERT INTO client_usage_samples (client_id, server_id, up_bytes, down_bytes, sampled_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (client_id, server_id, srv_up, srv_down, now_iso),
            )
        return self.get_client(client_id)

    def delete_client(self, client_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM clients WHERE id = ?", (client_id,))
            return cur.rowcount > 0

    def prune_usage_samples(self, keep_days: int = 30) -> int:
        cutoff = _utc_iso(_utc_now() - timedelta(days=max(1, int(keep_days))))
        with self.db.connection() as conn:
            cur = conn.execute(
                "DELETE FROM client_usage_samples WHERE sampled_at < ?",
                (cutoff,),
            )
            return int(cur.rowcount or 0)


class RoutingRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get_profile(self, profile_id: str = "default") -> RoutingProfileRead:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM routing_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            if row is None:
                now = _utc_iso()
                default = RoutingProfileUpdate()
                conn.execute(
                    """
                    INSERT INTO routing_profiles (
                        id, mode, categories_json, custom_vpn_domains_json,
                        custom_direct_domains_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile_id,
                        default.mode,
                        json.dumps(default.categories, ensure_ascii=False),
                        json.dumps(default.custom_vpn_domains, ensure_ascii=False),
                        json.dumps(default.custom_direct_domains, ensure_ascii=False),
                        now,
                    ),
                )
                return RoutingProfileRead(id=profile_id, updated_at=now, **default.model_dump())

        return RoutingProfileRead(
            id=row["id"],
            mode=row["mode"],
            categories=json.loads(row["categories_json"] or "[]"),
            custom_vpn_domains=json.loads(row["custom_vpn_domains_json"] or "[]"),
            custom_direct_domains=json.loads(row["custom_direct_domains_json"] or "[]"),
            updated_at=row["updated_at"],
        )

    def save_profile(
        self, payload: RoutingProfileUpdate, profile_id: str = "default"
    ) -> RoutingProfileRead:
        now = _utc_iso()
        clean_vpn = [d.strip().lower() for d in payload.custom_vpn_domains if d.strip()]
        clean_direct = [d.strip().lower() for d in payload.custom_direct_domains if d.strip()]
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO routing_profiles (
                    id, mode, categories_json, custom_vpn_domains_json,
                    custom_direct_domains_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    mode = excluded.mode,
                    categories_json = excluded.categories_json,
                    custom_vpn_domains_json = excluded.custom_vpn_domains_json,
                    custom_direct_domains_json = excluded.custom_direct_domains_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile_id,
                    payload.mode,
                    json.dumps(payload.categories, ensure_ascii=False),
                    json.dumps(clean_vpn, ensure_ascii=False),
                    json.dumps(clean_direct, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_profile(profile_id)


class BackupRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _row_to_backup(row: sqlite3.Row) -> BackupRead:
        path_str = row["archive_path"]
        keys = row.keys()
        return BackupRead(
            id=row["id"],
            server_id=row["server_id"],
            ssh_alias=row["ssh_alias"] if "ssh_alias" in keys else "",
            archive_path=path_str,
            filename=Path(path_str).name,
            size_bytes=int(row["size_bytes"] or 0),
            content_sha256=row["content_sha256"] if "content_sha256" in keys else "",
            catalog_version=int(row["catalog_version"] or 1) if "catalog_version" in keys else 1,
            verified_at=row["verified_at"] if "verified_at" in keys else None,
            verify_error=row["verify_error"] if "verify_error" in keys else "",
            created_at=row["created_at"],
        )

    def list_backups(self, server_id: str) -> list[BackupRead]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM backups WHERE server_id = ? ORDER BY created_at DESC",
                (server_id,),
            ).fetchall()
        return [self._row_to_backup(r) for r in rows]

    def get_backup(self, backup_id: str) -> BackupRead | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM backups WHERE id = ?", (backup_id,)).fetchone()
        return self._row_to_backup(row) if row else None

    def create_backup(
        self,
        server_id: str,
        archive_path: str,
        size_bytes: int,
        *,
        ssh_alias: str = "",
    ) -> BackupRead:
        bid = uuid.uuid4().hex[:12]
        now = _utc_iso()
        path = Path(archive_path)
        digest = self._sha256(path) if path.is_file() else ""
        verify_error = "" if digest else "файл отсутствует"
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO backups (
                    id, server_id, ssh_alias, archive_path, size_bytes, content_sha256,
                    catalog_version, verified_at, verify_error, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (
                    bid,
                    server_id,
                    ssh_alias,
                    archive_path,
                    size_bytes,
                    digest,
                    now if digest else None,
                    verify_error,
                    now,
                ),
            )
        rec = self.get_backup(bid)
        assert rec is not None
        return rec

    def delete_backup(self, backup_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM backups WHERE id = ?", (backup_id,))
            return cur.rowcount > 0

    def delete_for_server(self, server_id: str) -> int:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM backups WHERE server_id = ?", (server_id,))
            return cur.rowcount

    def verify_backup(self, backup_id: str) -> BackupRead | None:
        rec = self.get_backup(backup_id)
        if not rec:
            return None
        path = Path(rec.archive_path)
        now = _utc_iso()
        if not path.is_file():
            digest = ""
            verify_error = "файл отсутствует"
            verified_at = None
        else:
            digest = self._sha256(path)
            if rec.content_sha256 and digest != rec.content_sha256:
                verify_error = "хеш файла не совпал с каталогом"
                verified_at = None
            else:
                verify_error = ""
                verified_at = now
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE backups
                SET content_sha256 = CASE WHEN content_sha256 = '' THEN ? ELSE content_sha256 END,
                    verified_at = ?,
                    verify_error = ?
                WHERE id = ?
                """,
                (digest, verified_at, verify_error, backup_id),
            )
        return self.get_backup(backup_id)

    def index_files_on_disk(self, backups_root: Path) -> int:
        root = Path(backups_root)
        if not root.is_dir():
            return 0
        with self.db.connection() as conn:
            known = {
                row["archive_path"]
                for row in conn.execute("SELECT archive_path FROM backups").fetchall()
            }
        added = 0
        for server_dir in root.iterdir():
            if not server_dir.is_dir():
                continue
            for archive in server_dir.glob("*.tar.gz"):
                if archive.name.startswith("."):
                    continue
                path_str = str(archive)
                if path_str in known:
                    continue
                self.create_backup(
                    server_dir.name,
                    path_str,
                    archive.stat().st_size,
                    ssh_alias="",
                )
                known.add(path_str)
                added += 1
        return added

    def list_unattached(self, backups_root: Path) -> list[BackupRead]:
        self.index_files_on_disk(backups_root)
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM backups
                WHERE server_id NOT IN (SELECT id FROM servers)
                ORDER BY created_at DESC
                """
            ).fetchall()
        return [self._row_to_backup(row) for row in rows]

    def attach_backup(self, backup_id: str, server_id: str) -> tuple[BackupRead | None, str]:
        checked = self.verify_backup(backup_id)
        if checked is None:
            return None, "Бэкап не найден"
        if checked.verify_error:
            return checked, checked.verify_error
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE backups SET server_id = ? WHERE id = ?",
                (server_id, backup_id),
            )
        attached = self.get_backup(backup_id)
        return attached, ""


class CascadeRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _server_name_map(self, conn: sqlite3.Connection) -> dict[str, str]:
        rows = conn.execute("SELECT id, name FROM servers").fetchall()
        return {r["id"]: r["name"] for r in rows}

    @staticmethod
    def _row_to_cascade(row: sqlite3.Row, names: dict[str, str]) -> CascadeRead:
        return CascadeRead(
            id=row["id"],
            name=row["name"],
            entry_server_id=row["entry_server_id"],
            exit_server_id=row["exit_server_id"],
            backup_exit_server_id=row["backup_exit_server_id"],
            entry_server_name=names.get(row["entry_server_id"], row["entry_server_id"]),
            exit_server_name=names.get(row["exit_server_id"], row["exit_server_id"]),
            backup_exit_server_name=names.get(row["backup_exit_server_id"], "")
            if row["backup_exit_server_id"]
            else "",
            transport=row["transport"],
            mtu=int(row["mtu"]),
            failover_enabled=bool(row["failover_enabled"]),
            failover_timeout_sec=int(row["failover_timeout_sec"]),
            routing_mode=row["routing_mode"],
            routing_categories=json.loads(row["routing_categories_json"] or "[]"),
            custom_cascade_domains=json.loads(row["custom_cascade_domains_json"] or "[]"),
            custom_direct_domains=json.loads(row["custom_direct_domains_json"] or "[]"),
            service_routes=json.loads(row["service_routes_json"] or "{}"),
            publish_in_subscription=bool(row["publish_in_subscription"]) if "publish_in_subscription" in row.keys() else False,
            subscription_label=str(row["subscription_label"] or "") if "subscription_label" in row.keys() else "",
            entry_failover_enabled=bool(row["entry_failover_enabled"]) if "entry_failover_enabled" in row.keys() else True,
            entry_failover_active=bool(row["entry_failover_active"]) if "entry_failover_active" in row.keys() else False,
            enabled=bool(row["enabled"]),
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_cascades(self) -> list[CascadeRead]:
        with self.db.connection() as conn:
            names = self._server_name_map(conn)
            rows = conn.execute("SELECT * FROM cascades ORDER BY created_at DESC").fetchall()
        return [self._row_to_cascade(r, names) for r in rows]

    def get_cascade(self, cascade_id: str) -> CascadeRead | None:
        with self.db.connection() as conn:
            names = self._server_name_map(conn)
            row = conn.execute("SELECT * FROM cascades WHERE id = ?", (cascade_id,)).fetchone()
        return self._row_to_cascade(row, names) if row else None

    def create_cascade(self, payload: CascadeCreate) -> CascadeRead:
        if payload.entry_server_id == payload.exit_server_id:
            raise ValueError("Входной сервер (Сервер 1) и выходной сервер (Сервер 2) должны быть разными")
        backup_id = payload.backup_exit_server_id or None
        if backup_id and backup_id in {payload.entry_server_id, payload.exit_server_id}:
            raise ValueError("Резервный выходной сервер должен отличаться от Сервера 1 и Сервера 2")

        cid = uuid.uuid4().hex[:12]
        now = _utc_iso()
        clean_casc = [d.strip().lower() for d in payload.custom_cascade_domains if d.strip()]
        clean_direct = [d.strip().lower() for d in payload.custom_direct_domains if d.strip()]
        clean_routes = {
            k.strip(): v.strip()
            for k, v in (payload.service_routes or {}).items()
            if k.strip() and v.strip() and v.strip() != payload.entry_server_id
        }

        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO cascades (
                    id, name, entry_server_id, exit_server_id, backup_exit_server_id,
                    transport, mtu, failover_enabled, failover_timeout_sec,
                    routing_mode, routing_categories_json,
                    custom_cascade_domains_json, custom_direct_domains_json,
                    service_routes_json, publish_in_subscription, subscription_label,
                    entry_failover_enabled, entry_failover_active,
                    enabled, status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'ready', ?, ?)
                """,
                (
                    cid,
                    payload.name.strip(),
                    payload.entry_server_id,
                    payload.exit_server_id,
                    backup_id,
                    payload.transport,
                    payload.mtu,
                    int(payload.failover_enabled),
                    payload.failover_timeout_sec,
                    payload.routing_mode,
                    json.dumps(payload.routing_categories, ensure_ascii=False),
                    json.dumps(clean_casc, ensure_ascii=False),
                    json.dumps(clean_direct, ensure_ascii=False),
                    json.dumps(clean_routes, ensure_ascii=False),
                    int(payload.publish_in_subscription),
                    payload.subscription_label.strip(),
                    int(payload.entry_failover_enabled),
                    int(payload.enabled),
                    now,
                    now,
                ),
            )
        rec = self.get_cascade(cid)
        assert rec is not None
        return rec

    def update_cascade(self, cascade_id: str, payload: CascadeUpdate) -> CascadeRead | None:
        existing = self.get_cascade(cascade_id)
        if not existing:
            return None

        entry_id = payload.entry_server_id if payload.entry_server_id is not None else existing.entry_server_id
        exit_id = payload.exit_server_id if payload.exit_server_id is not None else existing.exit_server_id
        backup_id = (
            (payload.backup_exit_server_id or None)
            if payload.backup_exit_server_id is not None
            else existing.backup_exit_server_id
        )
        if entry_id == exit_id:
            raise ValueError("Входной сервер (Сервер 1) и выходной сервер (Сервер 2) должны быть разными")
        if backup_id and backup_id in {entry_id, exit_id}:
            raise ValueError("Резервный выходной сервер должен отличаться от Сервера 1 и Сервера 2")

        cats = payload.routing_categories if payload.routing_categories is not None else existing.routing_categories
        c_doms = (
            [d.strip().lower() for d in payload.custom_cascade_domains if d.strip()]
            if payload.custom_cascade_domains is not None
            else existing.custom_cascade_domains
        )
        d_doms = (
            [d.strip().lower() for d in payload.custom_direct_domains if d.strip()]
            if payload.custom_direct_domains is not None
            else existing.custom_direct_domains
        )
        s_routes = (
            {
                k.strip(): v.strip()
                for k, v in payload.service_routes.items()
                if k.strip() and v.strip() and v.strip() != entry_id
            }
            if payload.service_routes is not None
            else existing.service_routes
        )

        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE cascades
                SET name = ?, entry_server_id = ?, exit_server_id = ?, backup_exit_server_id = ?,
                    transport = ?, mtu = ?, failover_enabled = ?, failover_timeout_sec = ?,
                    routing_mode = ?, routing_categories_json = ?,
                    custom_cascade_domains_json = ?, custom_direct_domains_json = ?,
                    service_routes_json = ?, publish_in_subscription = ?, subscription_label = ?,
                    entry_failover_enabled = ?, enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    payload.name.strip() if payload.name is not None else existing.name,
                    entry_id,
                    exit_id,
                    backup_id,
                    payload.transport if payload.transport is not None else existing.transport,
                    payload.mtu if payload.mtu is not None else existing.mtu,
                    int(payload.failover_enabled if payload.failover_enabled is not None else existing.failover_enabled),
                    payload.failover_timeout_sec if payload.failover_timeout_sec is not None else existing.failover_timeout_sec,
                    payload.routing_mode if payload.routing_mode is not None else existing.routing_mode,
                    json.dumps(cats, ensure_ascii=False),
                    json.dumps(c_doms, ensure_ascii=False),
                    json.dumps(d_doms, ensure_ascii=False),
                    json.dumps(s_routes, ensure_ascii=False),
                    int(
                        payload.publish_in_subscription
                        if payload.publish_in_subscription is not None
                        else existing.publish_in_subscription
                    ),
                    (
                        payload.subscription_label.strip()
                        if payload.subscription_label is not None
                        else existing.subscription_label
                    ),
                    int(
                        payload.entry_failover_enabled
                        if payload.entry_failover_enabled is not None
                        else existing.entry_failover_enabled
                    ),
                    int(payload.enabled if payload.enabled is not None else existing.enabled),
                    _utc_iso(),
                    cascade_id,
                ),
            )
        return self.get_cascade(cascade_id)

    def set_status(self, cascade_id: str, status: str) -> CascadeRead | None:
        existing = self.get_cascade(cascade_id)
        if not existing:
            return None
        now = _utc_iso()
        with self.db.connection() as conn:
            if status == "active" and not existing.publish_in_subscription:
                conn.execute(
                    "UPDATE cascades SET status = 'ready', updated_at = ? WHERE entry_server_id = ? AND id != ? AND status = 'active' AND publish_in_subscription = 0",
                    (now, existing.entry_server_id, cascade_id),
                )
            conn.execute(
                "UPDATE cascades SET status = ?, entry_failover_active = CASE WHEN ? != 'active' THEN 0 ELSE entry_failover_active END, updated_at = ? WHERE id = ?",
                (status, status, now, cascade_id),
            )
        return self.get_cascade(cascade_id)

    def set_entry_failover_active(self, cascade_id: str, active: bool) -> CascadeRead | None:
        existing = self.get_cascade(cascade_id)
        if not existing:
            return None
        now = _utc_iso()
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE cascades SET entry_failover_active = ?, updated_at = ? WHERE id = ?",
                (int(active), now, cascade_id),
            )
        return self.get_cascade(cascade_id)

    def delete_cascade(self, cascade_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM cascades WHERE id = ?", (cascade_id,))
            return cur.rowcount > 0


class RemoteCleanupRepository:
    """Work left on a node that was offline when a cascade was torn down."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def enqueue(self, server_id: str, action: str) -> None:
        if action not in {"clear_cascade_entry", "clear_cascade_exit"}:
            raise ValueError(f"Неизвестное действие очистки: {action}")
        now = _utc_iso()
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO pending_remote_cleanups (
                    id, server_id, action, last_error, attempts, created_at, updated_at
                )
                VALUES (?, ?, ?, '', 0, ?, ?)
                ON CONFLICT(server_id, action) DO NOTHING
                """,
                (uuid.uuid4().hex[:12], server_id, action, now, now),
            )

    def list_pending(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_remote_cleanups ORDER BY created_at"
            ).fetchall()
        return [
            {
                "id": row["id"],
                "server_id": row["server_id"],
                "action": row["action"],
                "last_error": row["last_error"] or "",
                "attempts": int(row["attempts"] or 0),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def delete(self, job_id: str) -> None:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM pending_remote_cleanups WHERE id = ?", (job_id,))

    def record_failure(self, job_id: str, error: str) -> None:
        now = _utc_iso()
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE pending_remote_cleanups
                SET last_error = ?, attempts = attempts + 1, updated_at = ?
                WHERE id = ?
                """,
                ((error or "").strip()[:500], now, job_id),
            )


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get_json(self, key: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?", (key,)
            ).fetchone()
        if not row:
            return None
        return json.loads(row["value_json"])

    def set_json(self, key: str, value: dict[str, Any]) -> None:
        now = _utc_iso()
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), now),
            )

    def delete_json(self, key: str) -> None:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))

    def list_json_keys(self, prefix: str) -> list[str]:
        # substr() instead of LIKE: '_' in a prefix is a LIKE wildcard.
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT key FROM app_settings WHERE substr(key, 1, length(?)) = ? ORDER BY key",
                (prefix, prefix),
            ).fetchall()
        return [str(row["key"]) for row in rows]
