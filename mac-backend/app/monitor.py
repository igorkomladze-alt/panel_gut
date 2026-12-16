from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.db.repository import ClientRepository, ServerRepository
from app.proxy import AgentProxyClient, AgentProxyError
from app.ssh import SSHTunnelManager

logger = logging.getLogger(__name__)

# After the agent saved a sync but did not confirm applying it, the 60s stats loop waits this long before
# asking again for the same client set. Retrying every poll would restart client services every minute
# for as long as the failure lasts.
SYNC_RETRY_COOLDOWN_SECONDS = 600.0

# server_id -> (fingerprint of the unconfirmed sync, monotonic moment to retry)
_unconfirmed_sync: dict[str, tuple[str, float]] = {}

# One in-flight client sync per node. The poll loop and a manual deploy share it.
_server_sync_locks: dict[str, asyncio.Lock] = {}


def server_sync_lock(server_id: str) -> asyncio.Lock:
    lock = _server_sync_locks.get(server_id)
    if lock is None:
        lock = asyncio.Lock()
        _server_sync_locks[server_id] = lock
    return lock

SERVICE_TITLES = {"xray": "Xray", "hysteria2": "Hysteria2", "amneziawg": "AmneziaWG"}

_SYNC_REASONS = {"docker_unavailable": "Docker недоступен"}

# Per-service outcomes that leave nothing to retry.
_SETTLED_OUTCOMES = {"skipped", "restarted", "container_missing"}


def interpret_sync_response(res: dict[str, Any]) -> dict[str, Any]:
    """Read the agent's ``api/clients/sync`` reply the same way in every caller.

    Agents older than the fix reported a sync without a restart as not applied ("skipped") and put an
    enabled service whose container is missing into ``failed_services``. Both are read as current
    agents report them: the first is applied, the second is a warning that must not block the sync.
    """
    failed_services = [str(name) for name in (res.get("failed_services") or [])]
    raw_results = res.get("service_results")
    service_results = (
        {str(k): str(v) for k, v in raw_results.items()} if isinstance(raw_results, dict) else {}
    )
    missing_services = [str(name) for name in (res.get("missing_services") or [])]
    for name, outcome in service_results.items():
        if outcome == "container_missing" and name not in missing_services:
            missing_services.append(name)
    failed_services = [name for name in failed_services if name not in missing_services]

    nginx_reloaded = res.get("nginx_reloaded", True) is not False
    applied = bool(res.get("applied", True)) and not failed_services and nginx_reloaded
    if (
        not applied
        and not failed_services
        and nginx_reloaded
        and service_results
        and all(outcome in _SETTLED_OUTCOMES for outcome in service_results.values())
    ):
        applied = True

    warnings = [
        f"На узле нет контейнера сервиса «{SERVICE_TITLES.get(name, name)}»: конфиг сохранён, "
        "сервис не запущен"
        for name in missing_services
    ]
    return {
        "applied": applied,
        "failed_services": failed_services,
        "missing_services": missing_services,
        "service_results": service_results,
        "nginx_reloaded": nginx_reloaded,
        "warnings": warnings,
    }


def sync_not_applied_error(outcome: dict[str, Any]) -> str:
    """Message for a sync the node saved but did not confirm applying."""
    parts: list[str] = []
    for name in outcome["failed_services"]:
        raw = str(outcome["service_results"].get(name) or "")
        if raw in _SYNC_REASONS:
            reason = _SYNC_REASONS[raw]
        elif raw.startswith("error:"):
            reason = raw[len("error:"):].strip()[:160]
        else:
            reason = ""
        parts.append(f"{name} ({reason})" if reason else name)
    if parts:
        return f"Конфигурация сохранена, но сервисы не применили её: {', '.join(parts)}"
    if outcome["nginx_reloaded"] is False:
        return "Конфигурация сохранена, но NGINX на узле не перечитал конфигурацию подписок"
    return "Конфигурация сохранена, но применение на узле не подтверждено"


def client_cascade_protocols(client: Any, cascade_id: str) -> list[str]:
    """Return allowed protocols for a published cascade on a given client.

    Explicit override lives in ``client.server_protocols[f"cascade:{cascade_id}"]``.
    When not explicitly overridden yet, defaults to ``["vless_xhttp"]`` for any client
    that has ``vless_xhttp`` enabled globally or on at least one direct server.
    """
    key = f"cascade:{cascade_id}"
    srv_map = getattr(client, "server_protocols", None) or {}
    if key in srv_map:
        return [p for p in srv_map[key] if p in {"vless_xhttp", "vless_vision"}]
    enabled_global = set(getattr(client, "enabled_protocols", None) or [])
    if "vless_xhttp" in enabled_global:
        return ["vless_xhttp"]
    for plist in srv_map.values():
        if "vless_xhttp" in (plist or []):
            return ["vless_xhttp"]
    return []


def build_agent_clients_payload(
    clients_repo: ClientRepository,
    server_id: str | None = None,
) -> list[dict[str, Any]]:
    active_cascade_ids: list[str] = []
    if server_id is not None:
        try:
            with clients_repo.db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT id FROM cascades
                    WHERE entry_server_id = ?
                      AND status = 'active'
                      AND enabled = 1
                      AND publish_in_subscription = 1
                    """,
                    (server_id,),
                ).fetchall()
                active_cascade_ids = [str(r[0]) for r in rows if r[0]]
        except Exception:
            active_cascade_ids = []

    result: list[dict[str, Any]] = []
    for c in clients_repo.list_clients():
        if server_id is not None:
            srv_up, srv_down = clients_repo.get_server_usage(c.id, server_id)
            if c.server_protocols:
                effective_protocols = list(c.server_protocols.get(server_id, []))
                if (
                    active_cascade_ids
                    and "vless_xhttp" not in effective_protocols
                    and any(
                        "vless_xhttp" in client_cascade_protocols(c, cid)
                        for cid in active_cascade_ids
                    )
                ):
                    effective_protocols.append("vless_xhttp")
            else:
                effective_protocols = list(c.enabled_protocols)
        else:
            srv_up, srv_down = c.traffic_up_bytes, c.traffic_down_bytes
            effective_protocols = list(c.enabled_protocols)
        result.append(
            {
                "id": c.id,
                "name": c.name,
                "sub_token": c.sub_token,
                "vless_uuid": c.vless_uuid,
                "hysteria2_password": c.hysteria2_password,
                "use_warp": c.use_warp,
                "enabled_protocols": effective_protocols,
                "enabled": bool(c.enabled and c.status == "active"),
                "expires_at": c.expires_at,
                "traffic_limit_bytes": c.traffic_limit_bytes,
                "traffic_up_bytes": srv_up,
                "traffic_down_bytes": srv_down,
                "traffic_reset_epoch": c.traffic_reset_epoch,
                "notes": c.notes,
            }
        )
    return result


async def sync_clients_locked(
    server_id: str,
    *,
    local_port: int,
    clients_repo: ClientRepository,
    proxy: AgentProxyClient,
    restart_services: bool,
    respect_cooldown: bool = False,
    mark_on_confirm: bool = True,
) -> dict[str, Any]:
    """Send the current client catalog. Caller holds ``server_sync_lock(server_id)``."""
    revision = clients_repo.current_client_revision()
    desired_fp, desired_active_ids = clients_repo.compute_desired_sync_state()
    retry_state = _unconfirmed_sync.get(server_id)
    if (
        respect_cooldown
        and retry_state is not None
        and retry_state[0] == desired_fp
        and time.monotonic() < retry_state[1]
    ):
        return {
            "confirmed": False,
            "skipped_cooldown": True,
            "stale": False,
            "applied": False,
            "warnings": [],
            "failed_services": [],
            "revision": revision,
            "desired_fp": desired_fp,
            "desired_active_ids": desired_active_ids,
            "error": "Узел не подтвердил применение предыдущей синхронизации — повтор отложен",
            "raw": {},
        }
    try:
        res = await proxy.request(
            local_port=local_port,
            method="POST",
            path="api/clients/sync",
            json_body={
                "clients": build_agent_clients_payload(clients_repo, server_id=server_id),
                "restart_services": restart_services,
                "revision": revision,
            },
            timeout_override=60.0 if not respect_cooldown else 30.0,
        )
    except AgentProxyError as exc:
        clients_repo.mark_server_sync_error(server_id, exc.detail)
        return {
            "confirmed": False,
            "skipped_cooldown": False,
            "stale": False,
            "applied": False,
            "warnings": [],
            "failed_services": [],
            "revision": revision,
            "desired_fp": desired_fp,
            "desired_active_ids": desired_active_ids,
            "status_code": exc.status_code,
            "error": exc.detail,
            "raw": {},
        }
    if not isinstance(res, dict):
        res = {}
    outcome = interpret_sync_response(res)
    stale = bool(res.get("stale"))
    reported = res.get("applied_revision")
    revision_matches = reported is None or int(reported) == revision
    confirmed = bool(outcome["applied"]) and not stale and revision_matches
    if confirmed and mark_on_confirm:
        clients_repo.mark_server_synced(
            server_id, desired_fp, desired_active_ids, revision=revision
        )
        _unconfirmed_sync.pop(server_id, None)
        error = ""
    else:
        error = (
            "Узел уже принял более новую ревизию клиентов"
            if stale
            else ""
            if confirmed
            else sync_not_applied_error(outcome)
        )
        if error:
            clients_repo.mark_server_sync_error(server_id, error)
        if not confirmed and not stale and respect_cooldown:
            _unconfirmed_sync[server_id] = (
                desired_fp,
                time.monotonic() + SYNC_RETRY_COOLDOWN_SECONDS,
            )
        elif confirmed:
            _unconfirmed_sync.pop(server_id, None)
    return {
        **outcome,
        "confirmed": confirmed,
        "skipped_cooldown": False,
        "stale": stale,
        "revision": revision,
        "desired_fp": desired_fp,
        "desired_active_ids": desired_active_ids,
        "error": error,
        "raw": res,
    }


async def sync_clients_to_server(
    server_id: str,
    *,
    local_port: int,
    clients_repo: ClientRepository,
    proxy: AgentProxyClient,
    restart_services: bool,
    respect_cooldown: bool = False,
    mark_on_confirm: bool = True,
) -> dict[str, Any]:
    async with server_sync_lock(server_id):
        return await sync_clients_locked(
            server_id,
            local_port=local_port,
            clients_repo=clients_repo,
            proxy=proxy,
            restart_services=restart_services,
            respect_cooldown=respect_cooldown,
            mark_on_confirm=mark_on_confirm,
        )


async def poll_server_stats(
    server_id: str,
    clients_repo: ClientRepository,
    tunnels: SSHTunnelManager,
    proxy: AgentProxyClient,
) -> dict[str, Any]:
    local_port = tunnels.get_local_port(server_id)
    if local_port is None:
        return {"polled": False, "updated_clients": 0, "revoked_clients": []}

    try:
        agent_stats = await proxy.request(local_port, "GET", "api/clients/stats", timeout_override=15.0)
    except AgentProxyError:
        return {"polled": False, "updated_clients": 0, "revoked_clients": []}

    if not isinstance(agent_stats, list):
        return {"polled": False, "updated_clients": 0, "revoked_clients": []}

    updated = 0
    revoked_set: set[str] = set()
    needs_sync = False
    for item in agent_stats:
        cid = str(item.get("id", ""))
        existing = clients_repo.get_client(cid)
        if not existing:
            # Agent still has a client that was deleted on the control plane
            needs_sync = True
            continue
        prev_status = existing.status
        agent_epoch = int(item.get("traffic_reset_epoch", 0) or 0)
        is_online = bool(item.get("online", False))
        if agent_epoch < existing.traffic_reset_epoch:
            # Control plane has reset traffic, but this agent hasn't synced yet.
            # Keep local reset counters and push sync to the agent.
            needs_sync = True
            after = clients_repo.record_usage(
                client_id=cid,
                up_bytes=0,
                down_bytes=0,
                online=is_online,
                server_id=server_id,
            )
        else:
            after = clients_repo.record_usage(
                client_id=cid,
                up_bytes=int(item.get("up_bytes", 0) or 0),
                down_bytes=int(item.get("down_bytes", 0) or 0),
                online=is_online,
                server_id=server_id,
            )
        updated += 1
        if after and prev_status == "active" and after.status in {"expired", "quota_exceeded"}:
            revoked_set.add(after.name)

    desired_fp, desired_active_ids = clients_repo.compute_desired_sync_state()
    sync_state = clients_repo.get_server_sync_state(server_id)
    applied_fp = sync_state["applied_fingerprint"] if sync_state else ""
    applied_active_ids = set(sync_state["applied_active_ids"]) if sync_state else set()
    desired_active_set = set(desired_active_ids)

    # Detect any client that was active on this node (or present on agent) and is no longer active
    revoked_ids = applied_active_ids - desired_active_set
    if revoked_ids:
        clients_by_id = {c.id: c for c in clients_repo.list_clients()}
        for rid in revoked_ids:
            revoked_set.add(clients_by_id[rid].name if rid in clients_by_id else rid)

    agent_ids = {str(item.get("id", "")) for item in agent_stats}
    drift_detected = applied_fp != desired_fp or bool(sync_state and sync_state.get("last_error"))
    if drift_detected and not revoked_set:
        # Even if server was never synced before, flag any inactive clients that exist on the agent
        for c in clients_repo.list_clients():
            if c.id in agent_ids and c.status in {"expired", "quota_exceeded", "disabled"}:
                revoked_set.add(c.name)

    if sync_state and sync_state.get("applied_fingerprint"):
        active_set_changed = applied_active_ids != desired_active_set
    else:
        active_set_changed = agent_ids != desired_active_set

    synced = False
    sync_error: str | None = None
    if revoked_set or needs_sync or drift_detected:
        restart_requested = bool(revoked_set or active_set_changed)
        outcome = await sync_clients_to_server(
            server_id,
            local_port=local_port,
            clients_repo=clients_repo,
            proxy=proxy,
            restart_services=restart_requested,
            respect_cooldown=True,
        )
        synced = bool(outcome["confirmed"])
        sync_error = outcome["error"] or None

    return {
        "polled": True,
        "updated_clients": updated,
        "revoked_clients": sorted(revoked_set),
        "synced": synced,
        "sync_error": sync_error,
        "stats": agent_stats,
    }


async def run_stats_poll_loop(
    interval_seconds: float,
    servers_repo: ServerRepository,
    clients_repo: ClientRepository,
    tunnels: SSHTunnelManager,
    proxy: AgentProxyClient,
    on_tick: Any | None = None,
) -> None:
    tick = 0
    while True:
        await asyncio.sleep(interval_seconds)
        tick += 1
        try:
            servers = servers_repo.list_servers()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to list servers in stats poll loop")
            continue

        for srv in servers:
            if tunnels.get_local_port(srv.id) is None:
                continue
            try:
                await poll_server_stats(srv.id, clients_repo, tunnels, proxy)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Stats poll failed for server %s (%s)", srv.id, srv.name)

        if on_tick is not None:
            try:
                await on_tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Post-poll cleanup tick failed")

        # Prune old usage history samples roughly once per hour (or every 60 ticks)
        if tick % 60 == 0:
            try:
                clients_repo.prune_usage_samples(keep_days=30)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Failed to prune old client_usage_samples")
