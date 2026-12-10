"""Unified-domain decoy is a separate NGINX site. The server's own decoy stays on /html."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.docker_ctl import DockerController
from app.drivers.base import ServiceDriver
from app.main import create_agent_app
from app.runtime import mounted_file_matches
from app.state import AgentState, StateStore


def _client(tmp_path: Path) -> TestClient:
    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="/nonexistent-docker-bin",
        allow_unauthenticated=True,
    )
    return TestClient(create_agent_app(cfg))


def test_unified_decoy_is_written_beside_server_decoy_and_can_be_cleared(tmp_path: Path) -> None:
    client = _client(tmp_path)
    own = client.post(
        "/api/decoy/apply",
        json={"template": "cloud-platform", "custom_html": ""},
    )
    assert own.status_code == 200
    server_html = (tmp_path / "gateway" / "html" / "index.html").read_text(encoding="utf-8")

    applied = client.post(
        "/api/decoy/unified",
        json={
            "domain": "sub.example.test",
            "template": "design-studio",
            "custom_html": "",
        },
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["changed"] is True
    assert body["active"] is True
    assert body["domain"] == "sub.example.test"

    nginx = (tmp_path / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    assert "server_name sub.example.test;" in nginx
    assert "root /var/www/vpspanel-subs/_unified_html;" in nginx
    unified_html = (tmp_path / "gateway" / "subs" / "_unified_html" / "index.html").read_text(
        encoding="utf-8"
    )
    assert unified_html != server_html
    assert "<!doctype html>" in unified_html.lower()
    assert (tmp_path / "gateway" / "html" / "index.html").read_text(encoding="utf-8") == server_html

    exported = client.get("/api/decoy/export")
    assert exported.status_code == 200
    assert exported.json()["unified"]["domain"] == "sub.example.test"
    assert exported.json()["unified"]["template"] == "design-studio"

    again = client.post(
        "/api/decoy/unified",
        json={"domain": "sub.example.test", "template": "design-studio", "custom_html": ""},
    )
    assert again.status_code == 200
    assert again.json()["changed"] is False

    cleared = client.post(
        "/api/decoy/unified",
        json={"domain": "", "template": "random", "custom_html": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["active"] is False
    assert not (tmp_path / "gateway" / "subs" / "_unified_html").exists()
    assert (tmp_path / "gateway" / "html" / "index.html").read_text(encoding="utf-8") == server_html


def test_unified_domain_equal_to_server_domain_uses_server_decoy(tmp_path: Path) -> None:
    client = _client(tmp_path)
    state = AgentState()
    state.stack.gateway.domain = "node.example.test"
    state.stack.gateway.decoy_template = "logistics-hub"
    StateStore(tmp_path).save(state)

    res = client.post(
        "/api/decoy/unified",
        json={"domain": "node.example.test", "template": "status-page", "custom_html": ""},
    )
    assert res.status_code == 200, res.text
    assert res.json()["active"] is False
    assert "совпадает" in res.json()["message"]
    assert not (tmp_path / "gateway" / "subs" / "_unified_html").exists()


def test_server_decoy_apply_does_not_remove_unified_site(tmp_path: Path) -> None:
    client = _client(tmp_path)
    first = client.post(
        "/api/decoy/unified",
        json={"domain": "sub.example.test", "template": "dev-journal", "custom_html": ""},
    )
    assert first.status_code == 200
    before = (tmp_path / "gateway" / "subs" / "_unified_html" / "index.html").read_text(encoding="utf-8")

    server = client.post(
        "/api/decoy/apply",
        json={
            "template": "custom",
            "custom_html": "<!doctype html><html><body>Server only</body></html>",
        },
    )
    assert server.status_code == 200
    assert "Server only" in (tmp_path / "gateway" / "html" / "index.html").read_text(encoding="utf-8")
    assert (tmp_path / "gateway" / "subs" / "_unified_html" / "index.html").read_text(
        encoding="utf-8"
    ) == before
    stored = StateStore(tmp_path).load()
    assert stored.stack.gateway.decoy_template == "custom"
    assert stored.stack.gateway.unified_decoy_domain == "sub.example.test"
    assert stored.stack.gateway.unified_decoy_template == "dev-journal"


def test_unified_certificate_does_not_replace_the_node_domain(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path)
    store = StateStore(tmp_path)
    state = store.load()
    state.stack.gateway.domain = "node.example.test"
    state.stack.gateway.certbot_email = "owner@example.test"
    state.stack.hysteria2.sni = "node.example.test"
    state.stack.gateway.reality_sni = "www.microsoft.com"
    state.stack.xray.reality_sni = "www.microsoft.com"
    store.save(state)

    prepared = client.post(
        "/api/decoy/unified",
        json={"domain": "sub.example.test", "template": "status-page", "custom_html": ""},
    )
    assert prepared.status_code == 200, prepared.text

    def fake_issue(domain: str, email: str, data_dir: Path, host_data_dir: Path, docker: object) -> tuple[bool, str]:
        assert domain == "sub.example.test"
        assert email == "admin@example.test"
        live = Path(data_dir) / "letsencrypt" / "live" / domain
        live.mkdir(parents=True)
        (live / "fullchain.pem").write_text(
            "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n",
            encoding="utf-8",
        )
        (live / "privkey.pem").write_text(
            "-----BEGIN PRIVATE KEY-----\nMIIB\n-----END PRIVATE KEY-----\n",
            encoding="utf-8",
        )
        return True, "issued"

    docker = client.app.state.docker
    calls: list[list[str]] = []

    def fake_run(args: list[str], timeout: int = 30) -> SimpleNamespace:
        calls.append(args)
        if "sha256sum" in args:
            host = tmp_path / "gateway" / "nginx.d" / "default.conf"
            digest = hashlib.sha256(host.read_bytes()).hexdigest()
            return SimpleNamespace(returncode=0, stdout=f"{digest}  {args[-1]}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("app.main.ensure_letsencrypt_cert", fake_issue)
    monkeypatch.setattr(
        "app.main.deploy_compose_stack",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("stack was redeployed")),
    )
    monkeypatch.setattr(docker, "is_available", lambda: True)
    monkeypatch.setattr(
        docker,
        "inspect_container",
        lambda name: SimpleNamespace(
            name=name, exists=True, running=True, state="running", image=""
        ),
    )
    monkeypatch.setattr(docker, "_run", fake_run)

    issued = client.post(
        "/api/tls/unified",
        json={"domain": "sub.example.test", "email": "admin@example.test"},
    )
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["domain"] == "sub.example.test"
    assert body["tls_valid"] is True
    assert body["already"] is False

    stored = store.load()
    assert stored.stack.gateway.domain == "node.example.test"
    assert stored.stack.hysteria2.sni == "node.example.test"
    assert stored.stack.gateway.reality_sni == "www.microsoft.com"
    assert stored.stack.xray.reality_sni == "www.microsoft.com"
    nginx = (tmp_path / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    assert "server_name sub.example.test;" in nginx
    assert "/etc/letsencrypt/live/sub.example.test/fullchain.pem" in nginx
    assert calls == [
        ["exec", "vpspanel-gateway-nginx", "sha256sum", "/etc/nginx/conf.d/default.conf"],
        ["exec", "vpspanel-gateway-nginx", "nginx", "-t"],
        ["exec", "vpspanel-gateway-nginx", "nginx", "-s", "reload"],
    ]
    status = client.get("/api/tls/unified")
    assert status.status_code == 200, status.text
    assert status.json()["tls_valid"] is True
    assert status.json()["domain"] == "sub.example.test"

    missing = client.post("/api/tls/unified", json={"domain": "other.example.test", "email": ""})
    assert missing.status_code == 409
    assert store.load().stack.gateway.domain == "node.example.test"


def test_config_rewrite_keeps_the_file_inode(tmp_path: Path) -> None:
    path = tmp_path / "nginx.conf"
    ServiceDriver._atomic_write(path, "first\n", 0o644)
    inode = path.stat().st_ino
    ServiceDriver._atomic_write(path, "second\n", 0o644)
    assert path.stat().st_ino == inode
    assert path.read_text(encoding="utf-8") == "second\n"


def test_mounted_file_matches_compares_the_container_digest(tmp_path: Path) -> None:
    host = tmp_path / "default.conf"
    host.write_text("server { }\n", encoding="utf-8")
    digest = hashlib.sha256(host.read_bytes()).hexdigest()
    docker = DockerController("nonexistent")

    def run(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
        if "sha256sum" in args:
            return subprocess.CompletedProcess(args, 0, stdout=f"{digest}  {args[-1]}\n", stderr="")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="no")

    docker._run = run  # type: ignore[method-assign]
    ok, _ = mounted_file_matches(docker, "vpspanel-gateway-nginx", host, "/etc/nginx/conf.d/default.conf")
    assert ok is True

    def stale(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="0" * 64 + "  file\n", stderr="")

    docker._run = stale  # type: ignore[method-assign]
    ok, reason = mounted_file_matches(docker, "vpspanel-gateway-nginx", host, "/etc/nginx/conf.d/default.conf")
    assert ok is False
    assert "прежний" in reason


def test_unified_decoy_is_rejected_when_nginx_still_sees_the_old_file(tmp_path: Path) -> None:
    client = _client(tmp_path)
    with (
        patch("app.docker_ctl.DockerController.is_available", return_value=True),
        patch("app.main.mounted_file_matches", return_value=(False, "контейнер читает прежний файл конфигурации")),
        patch(
            "app.docker_ctl.DockerController.inspect_container",
            lambda self, name: type("S", (), {"state": "running", "exists": True, "running": True, "name": name})(),
        ),
    ):
        applied = client.post(
            "/api/decoy/unified",
            json={"domain": "sub.example.test", "template": "design-studio", "custom_html": ""},
        )
    assert applied.status_code == 500
    assert "прежний" in applied.json()["detail"]
    assert StateStore(tmp_path).load().stack.gateway.unified_decoy_domain == ""
