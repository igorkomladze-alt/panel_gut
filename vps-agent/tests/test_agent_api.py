from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.main import create_agent_app


def _make_client(tmp_path: Path) -> TestClient:
    settings = AgentSettings(
        data_dir=tmp_path / "data",
        docker_binary="nonexistent-docker-for-unit-test",
        allow_unauthenticated=True,
    )
    app = create_agent_app(settings)
    return TestClient(app)


def test_agent_health_metrics_and_doctor(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        metrics = client.get("/api/system/metrics")
        assert metrics.status_code == 200
        body = metrics.json()
        assert "cpu_percent" in body
        assert body["memory"]["total_bytes"] > 0
        assert body["disk"]["total_bytes"] > 0

        doctor = client.get("/api/doctor")
        assert doctor.status_code == 200
        report = doctor.json()
        assert report["overall"] in {"ok", "warn", "fail"}
        assert any(c["id"] == "data_dir" and c["status"] == "ok" for c in report["checks"])


def test_clients_crud_renders_xray_and_hysteria2_configs(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        created = client.post(
            "/api/clients",
            json={"name": "igor-mac", "notes": "Primary laptop"},
        )
        assert created.status_code == 201
        rec = created.json()
        assert rec["name"] == "igor-mac"
        assert rec["vless_uuid"]
        assert rec["hysteria2_password"]

        # Duplicate name -> 409
        dup = client.post("/api/clients", json={"name": "igor-mac"})
        assert dup.status_code == 409

        # Rendered files exist in data_dir
        assert (tmp_path / "data" / "xray" / "config.json").is_file()
        assert (tmp_path / "data" / "hysteria2" / "config.yaml").is_file()

        # Apply gateway config
        apply_gw = client.post("/api/services/gateway/action", json={"action": "apply"})
        assert apply_gw.status_code == 200
        assert (tmp_path / "data" / "gateway" / "haproxy.cfg").is_file()

        # Delete client
        deleted = client.delete(f"/api/clients/{rec['id']}")
        assert deleted.status_code == 200
        assert client.get("/api/clients").json() == []
