"""Unified-domain decoy: copy from a server or set a new template. Server decoy route stays separate."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.proxy import AgentProxyError


def _client(tmp_path: Path) -> TestClient:
    app = create_app(Settings(db_path=tmp_path / "unified-decoy.db"))
    return TestClient(app, base_url="http://127.0.0.1:8797")


def test_new_unified_decoy_is_stored_and_pushed_to_connected_server(tmp_path: Path) -> None:
    calls: list[tuple[str, str, Any]] = []
    with _client(tmp_path) as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Node 1", "ssh_alias": "node1-test", "domain": "node1.example.com"},
        ).json()

        async def fake_request(
            local_port: int,
            method: str,
            path: str,
            json_body: Any = None,
            params: dict[str, Any] | None = None,
            timeout_override: float | None = None,
        ) -> Any:
            calls.append((method, path, json_body))
            if path == "api/decoy/unified":
                return {"ok": True, "changed": True, "active": True}
            return {"ok": True, "applied": 0, "written": 0}

        client.app.state.tunnels.get_local_port = lambda sid: 17721 if sid == srv["id"] else None
        client.app.state.proxy.request = fake_request

        res = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "https://sub.example.com/path",
                "decoy": {
                    "mode": "new",
                    "template": "design-studio",
                    "custom_html": "",
                    "source_server_id": "",
                },
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["unified_domain"] == "sub.example.com"
        assert body["decoy"]["active"] is True
        assert body["decoy"]["applied"] == ["Node 1"]
        assert body["decoy"]["config"] == {
            "mode": "new",
            "source_server_id": "",
            "template": "design-studio",
            "has_custom_html": False,
        }
        unified_calls = [c for c in calls if c[1] == "api/decoy/unified"]
        assert unified_calls == [
            (
                "POST",
                "api/decoy/unified",
                {
                    "domain": "sub.example.com",
                    "template": "design-studio",
                    "custom_html": "",
                },
            )
        ]

        saved = client.get("/api/settings/subscription")
        assert saved.status_code == 200
        assert saved.json()["decoy"]["template"] == "design-studio"

        # A domain-only update must not wipe the decoy chosen earlier.
        calls.clear()
        keep = client.put(
            "/api/settings/subscription",
            json={"unified_domain": "sub.example.com"},
        )
        assert keep.status_code == 200
        assert keep.json()["decoy"]["config"]["mode"] == "new"
        assert keep.json()["decoy"]["config"]["template"] == "design-studio"


def test_clone_snapshots_server_decoy_and_offline_source_keeps_previous(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        src = client.post(
            "/api/servers",
            json={"name": "Источник", "ssh_alias": "src-test", "domain": "src.example.com"},
        ).json()
        client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {"mode": "new", "template": "status-page", "custom_html": "", "source_server_id": ""},
            },
        )

        async def fake_request(
            local_port: int,
            method: str,
            path: str,
            json_body: Any = None,
            params: dict[str, Any] | None = None,
            timeout_override: float | None = None,
        ) -> Any:
            if path == "api/decoy/export":
                return {
                    "template": "custom",
                    "resolved_template": "custom",
                    "is_custom": True,
                    "custom_html": "<!doctype html><html><body>From server</body></html>",
                }
            if path == "api/decoy/unified":
                assert json_body["template"] == "custom"
                assert "From server" in json_body["custom_html"]
                assert json_body["domain"] == "sub.example.com"
                return {"ok": True, "changed": True}
            return {"ok": True, "applied": 0}

        client.app.state.tunnels.get_local_port = lambda sid: 17722 if sid == src["id"] else None
        client.app.state.proxy.request = fake_request

        cloned = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {
                    "mode": "clone",
                    "source_server_id": src["id"],
                    "template": "random",
                    "custom_html": "",
                },
            },
        )
        assert cloned.status_code == 200, cloned.text
        cfg = cloned.json()["decoy"]["config"]
        assert cfg["mode"] == "clone"
        assert cfg["source_server_id"] == src["id"]
        assert cfg["template"] == "custom"
        assert cfg["has_custom_html"] is True

        client.app.state.tunnels.get_local_port = lambda sid: None
        missed = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {
                    "mode": "clone",
                    "source_server_id": src["id"],
                    "template": "random",
                    "custom_html": "",
                },
            },
        )
        assert missed.status_code == 200, missed.text
        assert "не подключён" in missed.json()["decoy"]["error"]
        assert missed.json()["decoy"]["config"]["template"] == "custom"
        assert missed.json()["decoy"]["config"]["has_custom_html"] is True


def test_clone_requires_known_server_and_custom_html_is_required(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        missing = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {"mode": "clone", "source_server_id": "no-such", "template": "random", "custom_html": ""},
            },
        )
        assert missing.status_code == 400

        empty_html = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {"mode": "new", "template": "custom", "custom_html": "   ", "source_server_id": ""},
            },
        )
        assert empty_html.status_code == 400


def test_clearing_domain_clears_unified_decoy_without_touching_server_decoy_route(tmp_path: Path) -> None:
    calls: list[str] = []
    with _client(tmp_path) as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Node 1", "ssh_alias": "node1-test", "domain": "node1.example.com"},
        ).json()

        async def fake_request(
            local_port: int,
            method: str,
            path: str,
            json_body: Any = None,
            params: dict[str, Any] | None = None,
            timeout_override: float | None = None,
        ) -> Any:
            calls.append(path)
            if path == "api/decoy/apply":
                return {
                    "ok": True,
                    "template": json_body["template"],
                    "resolved_template": "cloud-platform",
                    "message": "Сайт-заглушка обновлён (cloud-platform)",
                }
            if path == "api/decoy/unified":
                return {"ok": True, "changed": True, "active": bool(json_body.get("domain"))}
            return {"ok": True, "applied": 0}

        client.app.state.tunnels.get_local_port = lambda sid: 17723 if sid == srv["id"] else None
        client.app.state.proxy.request = fake_request

        client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {"mode": "new", "template": "logistics-hub", "custom_html": "", "source_server_id": ""},
            },
        )
        cleared = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "",
                "decoy": {"mode": "none", "template": "random", "custom_html": "", "source_server_id": ""},
            },
        )
        assert cleared.status_code == 200
        assert cleared.json()["unified_domain"] == ""
        assert cleared.json()["decoy"]["active"] is False
        assert cleared.json()["decoy"]["config"]["mode"] == "none"

        server_decoy = client.post(
            f"/api/servers/{srv['id']}/decoy",
            json={"template": "cloud-platform", "custom_html": ""},
        )
        assert server_decoy.status_code == 200
        assert server_decoy.json()["template"] == "cloud-platform"
        assert "api/decoy/apply" in calls
        assert client.get("/api/settings/subscription").json()["decoy"]["mode"] == "none"


def test_unified_push_reports_proxy_failure(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Node 1", "ssh_alias": "node1-test", "domain": "node1.example.com"},
        ).json()

        async def fake_request(
            local_port: int,
            method: str,
            path: str,
            json_body: Any = None,
            params: dict[str, Any] | None = None,
            timeout_override: float | None = None,
        ) -> Any:
            if path == "api/decoy/unified":
                raise AgentProxyError(500, "NGINX отклонил конфигурацию")
            return {"ok": True, "applied": 0}

        client.app.state.tunnels.get_local_port = lambda sid: 17724 if sid == srv["id"] else None
        client.app.state.proxy.request = fake_request
        res = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "sub.example.com",
                "decoy": {"mode": "new", "template": "dev-journal", "custom_html": "", "source_server_id": ""},
            },
        )
        assert res.status_code == 200
        failed = res.json()["decoy"]["failed"]
        assert failed[0]["server_name"] == "Node 1"
        assert "NGINX" in failed[0]["error"]


def test_saving_unified_domain_can_issue_its_own_certificate(tmp_path: Path) -> None:
    calls: list[tuple[str, str, Any]] = []
    with _client(tmp_path) as client:
        online = client.post(
            "/api/servers",
            json={"name": "Online", "ssh_alias": "online-test", "domain": "node.example.com"},
        ).json()
        offline = client.post(
            "/api/servers",
            json={"name": "Offline", "ssh_alias": "offline-test", "domain": "other.example.com"},
        ).json()

        async def fake_request(
            local_port: int,
            method: str,
            path: str,
            json_body: Any = None,
            params: dict[str, Any] | None = None,
            timeout_override: float | None = None,
        ) -> Any:
            calls.append((method, path, json_body))
            if path == "api/tls/unified" and method == "GET":
                return {"domain": "sub.example.com", "tls_valid": True, "expires_in_days": 89}
            if path == "api/tls/unified":
                assert timeout_override == 240.0
                return {
                    "ok": True,
                    "domain": json_body["domain"],
                    "tls_valid": True,
                    "already": False,
                    "expires_in_days": 89,
                }
            if path == "api/decoy/unified":
                return {"ok": True, "changed": True, "active": True}
            return {"ok": True, "applied": 0, "written": 0}

        def port_for(server_id: str) -> int | None:
            if server_id == online["id"]:
                return 17731
            if server_id == offline["id"]:
                return None
            return None

        client.app.state.tunnels.get_local_port = port_for
        client.app.state.proxy.request = fake_request

        res = client.put(
            "/api/settings/subscription",
            json={
                "unified_domain": "https://sub.example.com/",
                "tls_email": "admin@example.com",
                "issue_certificate": True,
                "decoy": {
                    "mode": "new",
                    "template": "status-page",
                    "custom_html": "",
                    "source_server_id": "",
                },
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tls_email"] == "admin@example.com"
        assert body["tls"]["requested"] is True
        assert body["tls"]["issued"] == [
            {
                "server_id": online["id"],
                "server_name": "Online",
                "expires_in_days": 89,
                "already": False,
            }
        ]
        assert body["tls"]["skipped_offline"] == ["Offline"]
        assert body["tls"]["failed"] == []
        assert body["certificates"] == [
            {
                "server_id": online["id"],
                "server_name": "Online",
                "state": "issued",
                "expires_in_days": 89,
            },
            {
                "server_id": offline["id"],
                "server_name": "Offline",
                "state": "offline",
                "expires_in_days": None,
            },
        ]
        tls_calls = [c for c in calls if c[1] == "api/tls/unified" and c[0] == "POST"]
        decoy_calls = [c for c in calls if c[1] == "api/decoy/unified"]
        assert decoy_calls and calls.index(decoy_calls[0]) < calls.index(tls_calls[0])
        assert tls_calls == [
            (
                "POST",
                "api/tls/unified",
                {"domain": "sub.example.com", "email": "admin@example.com"},
            )
        ]
        assert client.get("/api/settings/subscription").json()["tls_email"] == "admin@example.com"

        calls.clear()
        kept = client.put(
            "/api/settings/subscription",
            json={"unified_domain": "sub.example.com"},
        )
        assert kept.status_code == 200, kept.text
        assert kept.json()["tls"]["requested"] is False
        assert kept.json()["tls_email"] == "admin@example.com"
        assert [c for c in calls if c[1] == "api/tls/unified" and c[0] == "POST"] == []

        bad = client.put(
            "/api/settings/subscription",
            json={"unified_domain": "sub.example.com", "tls_email": "not-an-email"},
        )
        assert bad.status_code == 400
