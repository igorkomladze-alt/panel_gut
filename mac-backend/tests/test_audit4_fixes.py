from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import CascadeRepository, SettingsRepository
from app.db.models import ClientCreate, ServerCreate, TunnelStatus
from app.main import create_app
from app.monitor import SYNC_RETRY_COOLDOWN_SECONDS, poll_server_stats
from app.proxy import AgentProxyError


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
        )
    )


# --- sync outcome: "not applied" without a restart, missing container, unconfirmed restart ---

_NO_RESTART_RESULTS = {"xray": "skipped", "hysteria2": "skipped", "amneziawg": "skipped"}

# Agents deployed before the fix answered a sync that needed no restart with applied=False.
OLD_AGENT_NO_RESTART: dict[str, Any] = {
    "synced": 1,
    "active": 1,
    "saved": True,
    "applied": False,
    "services_applied": False,
    "nginx_reloaded": True,
    "restarted": [],
    "failed_services": [],
    "service_results": _NO_RESTART_RESULTS,
    "pruned_subscriptions": [],
}

NEW_AGENT_NO_RESTART: dict[str, Any] = {
    **OLD_AGENT_NO_RESTART,
    "applied": True,
    "services_applied": True,
    "restart_requested": False,
    "restart_forced_by_limits": False,
    "missing_services": [],
    "warnings": [],
}

# The amneziawg container was never created; xray/hysteria2 restarted fine.
OLD_AGENT_MISSING_CONTAINER: dict[str, Any] = {
    "synced": 1,
    "active": 1,
    "saved": True,
    "applied": False,
    "services_applied": False,
    "nginx_reloaded": True,
    "restarted": ["xray", "hysteria2"],
    "failed_services": ["amneziawg"],
    "service_results": {
        "xray": "restarted",
        "hysteria2": "restarted",
        "amneziawg": "container_missing",
    },
    "pruned_subscriptions": [],
}

NEW_AGENT_MISSING_CONTAINER: dict[str, Any] = {
    **OLD_AGENT_MISSING_CONTAINER,
    "applied": True,
    "services_applied": True,
    "restart_requested": True,
    "restart_forced_by_limits": False,
    "failed_services": [],
    "missing_services": ["amneziawg"],
    "warnings": ["Сервис AmneziaWG 3.1 (amneziawg-go) включён, но его контейнер отсутствует"],
}

UNCONFIRMED_RESTART: dict[str, Any] = {
    "synced": 1,
    "active": 1,
    "saved": True,
    "applied": False,
    "services_applied": False,
    "nginx_reloaded": True,
    "restarted": ["hysteria2"],
    "failed_services": ["xray"],
    "service_results": {"xray": "error: docker daemon hung", "hysteria2": "restarted"},
    "pruned_subscriptions": [],
}


class _FakeAgent:
    """Answers the panel on behalf of connected nodes and records what it was asked."""

    def __init__(self, sync_reply: dict[str, Any] | Exception | None = None) -> None:
        self.sync_reply = sync_reply if sync_reply is not None else {"synced": 1, "active": 1, "applied": True}
        self.sync_bodies: list[dict[str, Any]] = []
        self.published_tokens: list[str] = []
        self.agent_stats: list[dict[str, Any]] = []
        self.calls: list[tuple[int, str, str, Any]] = []
        self.stack_config: dict[str, Any] = {"gateway": {}, "xray": {}, "hysteria2": {}}
        # (method, path) -> reply, or an exception to raise
        self.replies: dict[tuple[str, str], Any] = {}

    async def request(
        self,
        local_port: int,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> Any:
        self.calls.append((local_port, method, path, json_body))
        override = self.replies.get((method, path))
        if override is not None:
            if isinstance(override, Exception):
                raise override
            return override
        if path == "api/clients/sync":
            self.sync_bodies.append(json_body)
            if isinstance(self.sync_reply, Exception):
                raise self.sync_reply
            return self.sync_reply
        if path == "api/clients/stats":
            return self.agent_stats
        if path == "api/subscriptions/publish":
            self.published_tokens.append(str((json_body or {}).get("sub_token")))
            return {"reloaded": True}
        if path == "api/stack/config" and method == "GET":
            return self.stack_config
        return {"ok": True}

    def asked(self, method: str, path: str, *, port: int | None = None) -> list[Any]:
        """Bodies of the recorded (method, path) requests, optionally narrowed to one tunnel port."""
        return [
            body
            for call_port, call_method, call_path, body in self.calls
            if call_method == method
            and call_path == path
            and (port is None or call_port == port)
        ]


@contextmanager
def connected_node(
    app: Any,
    sync_reply: dict[str, Any] | Exception | None = None,
    ports: dict[str, int] | None = None,
) -> Iterator[_FakeAgent]:
    """Make panel servers look connected (all through 17700, or per server id) and faked by one agent."""
    agent = _FakeAgent(sync_reply)

    def local_port(server_id: str) -> int | None:
        return 17700 if ports is None else ports.get(server_id)

    with (
        patch.object(app.state.tunnels, "get_local_port", side_effect=local_port),
        patch.object(app.state.proxy, "request", side_effect=agent.request),
    ):
        yield agent


@pytest.mark.parametrize("sync_reply", [OLD_AGENT_NO_RESTART, NEW_AGENT_NO_RESTART], ids=["old_agent", "new_agent"])
def test_edit_that_needs_no_restart_is_not_reported_as_a_failed_sync(
    tmp_path: Path, sync_reply: dict[str, Any]
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node A", "ssh_alias": "lab-a"}).json()
        client = http.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()

        with connected_node(app, sync_reply) as agent:
            res = http.patch(f"/api/clients/{client['id']}", json={"notes": "paid in cash"})

        assert res.status_code == 200, res.text
        assert agent.sync_bodies[0]["restart_services"] is False
        sync = res.json()["sync"]
        assert sync["ok"] is True
        assert sync["errors"] == []
        assert sync["synced_count"] == 1
        assert sync["warnings"] == []
        assert app.state.clients_repo.needs_server_sync(srv["id"]) is False


@pytest.mark.parametrize(
    "sync_reply",
    [OLD_AGENT_MISSING_CONTAINER, NEW_AGENT_MISSING_CONTAINER],
    ids=["old_agent", "new_agent"],
)
def test_enabled_service_without_container_is_a_warning_not_a_failed_sync(
    tmp_path: Path, sync_reply: dict[str, Any]
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node A", "ssh_alias": "lab-a"}).json()
        client = http.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()

        # A protocol change alters what the client services run, so the panel asks for a restart.
        with connected_node(app, sync_reply) as agent:
            res = http.patch(f"/api/clients/{client['id']}", json={"enabled_protocols": ["vless_xhttp"]})

        assert res.status_code == 200, res.text
        assert agent.sync_bodies[0]["restart_services"] is True
        sync = res.json()["sync"]
        assert sync["ok"] is True
        assert sync["errors"] == []
        assert [w["server_name"] for w in sync["warnings"]] == ["Node A"]
        assert "AmneziaWG" in sync["warnings"][0]["warning"]
        sync_state = app.state.clients_repo.get_server_sync_state(srv["id"])
        assert sync_state["last_error"] == ""
        assert app.state.clients_repo.needs_server_sync(srv["id"]) is False


def test_unconfirmed_restart_keeps_the_server_unsynced_but_still_publishes_subscriptions(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node A", "ssh_alias": "lab-a"}).json()
        client = http.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()

        with connected_node(app, UNCONFIRMED_RESTART) as agent:
            res = http.post(f"/api/servers/{srv['id']}/sync-clients")

        assert res.status_code == 502, res.text
        assert "xray (docker daemon hung)" in res.json()["detail"]
        assert agent.published_tokens == [client["sub_token"]]
        assert app.state.clients_repo.needs_server_sync(srv["id"]) is True


def _expired_client_setup(app: Any) -> tuple[str, str]:
    """A node that was synced while alice was active; she has expired since."""
    repo, clients_repo = app.state.repo, app.state.clients_repo
    srv = repo.create_server(ServerCreate(name="Node Retry", ssh_alias="lab-retry"))
    client = clients_repo.create_client(ClientCreate(name="alice", duration_days=30))
    fp_active, active_ids = clients_repo.compute_desired_sync_state()
    assert client.id in active_ids
    clients_repo.mark_server_synced(srv.id, fp_active, active_ids)
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with clients_repo.db.connection() as conn:
        conn.execute("UPDATE clients SET expires_at = ? WHERE id = ?", (past_iso, client.id))
    return srv.id, client.id


async def test_stats_poll_keeps_the_node_unsynced_until_the_agent_confirms_and_paces_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    repo, clients_repo, tunnels, proxy = app.state.repo, app.state.clients_repo, app.state.tunnels, app.state.proxy
    srv_id, client_id = _expired_client_setup(app)

    clock = SimpleNamespace(now=1_000.0)
    monkeypatch.setattr("app.monitor.time", SimpleNamespace(monotonic=lambda: clock.now))
    with connected_node(app, UNCONFIRMED_RESTART) as agent:
        agent.agent_stats = [
            {
                "id": client_id,
                "name": "alice",
                "up_bytes": 10,
                "down_bytes": 20,
                "traffic_reset_epoch": 0,
                "online": False,
            }
        ]
        first = await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
        assert first["synced"] is False
        assert "xray" in (first["sync_error"] or "")
        assert "alice" in first["revoked_clients"]
        assert agent.sync_bodies[0]["restart_services"] is True
        assert clients_repo.needs_server_sync(srv_id) is True

        # Polls inside the cooldown must not ask the node to restart its services again.
        for _ in range(3):
            clock.now += 60.0
            again = await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
            assert again["synced"] is False
        assert len(agent.sync_bodies) == 1

        # A changed client set is a new sync, not a retry: it is sent right away.
        with clients_repo.db.connection() as conn:
            conn.execute("UPDATE clients SET name = ? WHERE id = ?", ("alicia", client_id))
        clock.now += 60.0
        await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
        assert len(agent.sync_bodies) == 2

        agent.sync_reply = {"synced": 1, "active": 0, "applied": True}
        clock.now += SYNC_RETRY_COOLDOWN_SECONDS
        recovered = await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
        assert recovered["synced"] is True
        assert len(agent.sync_bodies) == 3
        assert clients_repo.needs_server_sync(srv_id) is False

        await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
        assert len(agent.sync_bodies) == 3


async def test_stats_poll_retries_a_transport_error_on_the_next_poll(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    clients_repo, tunnels, proxy = app.state.clients_repo, app.state.tunnels, app.state.proxy
    srv_id, _client_id = _expired_client_setup(app)

    with connected_node(app, AgentProxyError(504, "agent timeout")) as agent:
        first = await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
        assert first["synced"] is False
        assert first["sync_error"] == "agent timeout"

        agent.sync_reply = {"synced": 1, "active": 0, "applied": True}
        second = await poll_server_stats(srv_id, clients_repo, tunnels, proxy)
        assert second["synced"] is True
        assert len(agent.sync_bodies) == 2


# --- deleting an active cascade: the entry must stop routing through the bridge before it is revoked ---

def _active_cascade(app: Any, http: TestClient, *, name: str, entry: str, exit_: str) -> dict[str, Any]:
    created = http.post(
        "/api/cascades",
        json={"name": name, "entry_server_id": entry, "exit_server_id": exit_},
    )
    assert created.status_code == 201, created.text
    cascade = created.json()
    assert CascadeRepository(app.state.repo.db).set_status(cascade["id"], "active") is not None
    return cascade


def _two_servers(http: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    entry = http.post("/api/servers", json={"name": "Entry", "ssh_alias": "lab-entry"}).json()
    exit_ = http.post("/api/servers", json={"name": "Exit", "ssh_alias": "lab-exit"}).json()
    return entry, exit_


def test_deleting_an_active_cascade_disables_it_on_the_entry_before_revoking_the_bridge(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        entry, exit_ = _two_servers(http)
        cascade = _active_cascade(
            app, http, name="RU-EU", entry=entry["id"], exit_=exit_["id"]
        )
        ports = {entry["id"]: 17701, exit_["id"]: 17702}

        with connected_node(app, ports=ports) as agent:
            res = http.delete(f"/api/cascades/{cascade['id']}")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["deleted"] is True
        assert body["warnings"] == []
        assert body["cleaned_exit_servers"] == [exit_["id"]]
        assert agent.asked("POST", "api/cascade/clear", port=17701) == [None]
        assert agent.asked("PUT", "api/stack/config", port=17702) == [
            {"xray": {"cascade_bridge_uuid": ""}}
        ]
        assert agent.asked("POST", "api/services/xray/action", port=17702) == [{"action": "restart"}]
        clear_at = agent.calls.index((17701, "POST", "api/cascade/clear", None))
        first_exit_call = next(i for i, call in enumerate(agent.calls) if call[0] == 17702)
        assert clear_at < first_exit_call
        assert http.get("/api/cascades").json() == []


def test_deleting_an_active_cascade_is_refused_while_the_entry_cannot_be_reached(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        entry, exit_ = _two_servers(http)
        cascade = _active_cascade(app, http, name="RU-EU", entry=entry["id"], exit_=exit_["id"])

        def unreachable(server_id: str, alias: str, remote_port: int) -> TunnelStatus:
            return TunnelStatus(server_id=server_id, state="error", last_error="ssh timed out")

        with (
            patch.object(app.state.tunnels, "connect", side_effect=unreachable),
            patch.object(app.state.proxy, "request") as proxy_request,
        ):
            res = http.delete(f"/api/cascades/{cascade['id']}")

        assert res.status_code == 502, res.text
        detail = res.json()["detail"]
        assert "«Entry»" in detail and "Каскад не удалён" in detail
        proxy_request.assert_not_called()
        still_there = http.get("/api/cascades").json()
        assert [c["id"] for c in still_there] == [cascade["id"]]
        assert still_there[0]["status"] == "active"


def test_deleting_an_active_cascade_keeps_exits_when_the_entry_refuses_to_disable_it(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        entry, exit_ = _two_servers(http)
        cascade = _active_cascade(app, http, name="RU-EU", entry=entry["id"], exit_=exit_["id"])

        with connected_node(
            app,
            ports={entry["id"]: 17701, exit_["id"]: 17702},
        ) as agent:
            agent.replies[("POST", "api/cascade/clear")] = AgentProxyError(
                500, "Ошибка перезапуска Xray: boom"
            )
            res = http.delete(f"/api/cascades/{cascade['id']}")

        assert res.status_code == 502, res.text
        assert "Ошибка перезапуска Xray: boom" in res.json()["detail"]
        assert agent.asked("PUT", "api/stack/config") == []
        assert agent.asked("POST", "api/services/xray/action") == []
        assert [c["id"] for c in http.get("/api/cascades").json()] == [cascade["id"]]


# --- cached stack config: no orphaned copies of node secrets in the panel DB ---

_REALITY_PUBLIC_KEY = "kFZHeAJBxBvzvOZB4QmcCYHiQ7T0LX9hYhV-yZgj0ZU"

FULL_STACK: dict[str, Any] = {
    "gateway": {
        "domain": "vpn.example.test",
        "self_steal_active": True,
        "certbot_email": "admin@example.test",
        "custom_decoy_html": "<html>decoy</html>",
    },
    "xray": {
        "reality_private_key": "REALITY-PRIVATE-KEY",
        "reality_public_key": _REALITY_PUBLIC_KEY,
        "reality_short_id": "a1b2c3d4",
        "reality_sni": "www.microsoft.com",
        "xhttp_sni": "www.apple.com",
        "transport": "xhttp",
        "path": "/api/v2/sync-test",
        "utls_fingerprint": "chrome",
        "cascade_bridge_uuid": "bridge-uuid",
    },
    "hysteria2": {
        "listen_port": 41234,
        "port_hopping": "20000-20999",
        "port_hopping_active": True,
        "sni": "vpn.example.test",
        "mode": "salamander_hopping",
        "salamander_password": "obfs-password-for-clients",
        "insecure": False,
        "pin_sha256": "",
        "traffic_stats_secret": "STATS-SECRET",
    },
    "amneziawg": {
        "enabled": True,
        "server_private_key": "AWG-PRIVATE-KEY",
        "server_public_key": "AWG-PUBLIC-KEY",
    },
}

# Everything subscription links are built from, and nothing else.
PROJECTED_STACK: dict[str, Any] = {
    "gateway": {"domain": "vpn.example.test", "self_steal_active": True},
    "xray": {
        "reality_public_key": _REALITY_PUBLIC_KEY,
        "reality_short_id": "a1b2c3d4",
        "reality_sni": "www.microsoft.com",
        "xhttp_sni": "www.apple.com",
        "transport": "xhttp",
        "path": "/api/v2/sync-test",
        "utls_fingerprint": "chrome",
    },
    "hysteria2": {
        "listen_port": 41234,
        "port_hopping": "20000-20999",
        "port_hopping_active": True,
        "sni": "vpn.example.test",
        "mode": "salamander_hopping",
        "salamander_password": "obfs-password-for-clients",
        "insecure": False,
        "pin_sha256": "",
    },
}


def _export_uris(http: TestClient, client_id: str, server_id: str) -> list[str]:
    res = http.get(f"/api/clients/{client_id}/export", params={"server_id": server_id})
    assert res.status_code == 200, res.text
    return res.json()["uris"]


def test_cached_stack_keeps_only_what_subscription_links_need(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post(
            "/api/servers",
            json={"name": "Node A", "ssh_alias": "lab-a", "host": "203.0.113.10", "domain": "vpn.example.test"},
        ).json()
        client = http.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()

        with connected_node(app) as agent:
            agent.stack_config = FULL_STACK
            uris = _export_uris(http, client["id"], srv["id"])

        assert any(f"pbk={_REALITY_PUBLIC_KEY}" in uri for uri in uris)
        cached = SettingsRepository(app.state.repo.db).get_json(f"stack_cache:{srv['id']}")
        assert cached == PROJECTED_STACK


def test_subscription_for_an_offline_node_is_built_from_the_cached_projection(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post(
            "/api/servers",
            json={"name": "Node A", "ssh_alias": "lab-a", "host": "203.0.113.10", "domain": "vpn.example.test"},
        ).json()
        client = http.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()
        SettingsRepository(app.state.repo.db).set_json(f"stack_cache:{srv['id']}", PROJECTED_STACK)

        # No tunnel: the node is offline, the links come from the cache alone.
        uris = _export_uris(http, client["id"], srv["id"])

        assert any(f"pbk={_REALITY_PUBLIC_KEY}" in uri for uri in uris)
        assert any(":41234?" in uri and "obfs-password=obfs-password-for-clients" in uri for uri in uris)


def test_removing_a_server_drops_its_cached_stack(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node A", "ssh_alias": "lab-a"}).json()
        settings = SettingsRepository(app.state.repo.db)
        settings.set_json(f"stack_cache:{srv['id']}", FULL_STACK)

        assert http.delete(f"/api/servers/{srv['id']}").status_code == 200

        assert settings.get_json(f"stack_cache:{srv['id']}") is None


def test_startup_drops_orphaned_caches_and_strips_secrets_from_cached_stacks(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    srv = app.state.repo.create_server(ServerCreate(name="Node A", ssh_alias="lab-a"))
    settings = SettingsRepository(app.state.repo.db)
    settings.set_json(f"stack_cache:{srv.id}", FULL_STACK)
    settings.set_json("stack_cache:server-that-was-removed", FULL_STACK)
    settings.set_json("unrelated_setting", {"keep": True})

    with TestClient(app, base_url="http://127.0.0.1:8797"):
        pass

    assert settings.get_json("stack_cache:server-that-was-removed") is None
    assert settings.get_json(f"stack_cache:{srv.id}") == PROJECTED_STACK
    assert settings.get_json("unrelated_setting") == {"keep": True}
