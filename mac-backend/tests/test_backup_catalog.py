from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import BackupRepository
from app.main import create_app


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
        )
    )


def test_archive_can_be_attached_after_the_server_card_is_deleted(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Old", "ssh_alias": "old-node"}).json()
        archive = tmp_path / "backups" / srv["id"] / "old-node.tar.gz"
        archive.parent.mkdir(parents=True)
        payload = b"vpspanel-archive"
        archive.write_bytes(payload)
        expected = hashlib.sha256(payload).hexdigest()
        stored = BackupRepository(app.state.repo.db).create_backup(
            srv["id"], str(archive), len(payload), ssh_alias="old-node"
        )
        assert stored.content_sha256 == expected
        assert stored.verify_error == ""

        deleted = http.delete(f"/api/servers/{srv['id']}")
        assert deleted.status_code == 200
        assert archive.is_file()

        loose = http.get("/api/backups/unattached")
        assert loose.status_code == 200
        assert [item["id"] for item in loose.json()] == [stored.id]
        assert loose.json()[0]["content_sha256"] == expected

        new = http.post("/api/servers", json={"name": "New", "ssh_alias": "new-node"}).json()
        attached = http.post(f"/api/servers/{new['id']}/backups/{stored.id}/attach")
        assert attached.status_code == 200, attached.text
        listed = http.get(f"/api/servers/{new['id']}/backups")
        assert listed.json()[0]["content_sha256"] == expected
        assert http.get("/api/backups/unattached").json() == []

        archive.write_bytes(b"tampered")
        rejected = http.post(f"/api/servers/{new['id']}/backups/{stored.id}/attach")
        assert rejected.status_code == 409
        assert "хеш" in rejected.json()["detail"]


def test_unindexed_archive_file_is_added_to_the_catalog(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        archive = tmp_path / "backups" / "gone-server" / "snap.tar.gz"
        archive.parent.mkdir(parents=True)
        archive.write_bytes(b"orphan-bytes")
        listed = http.get("/api/backups/unattached")
        assert listed.status_code == 200
        body = listed.json()
        assert len(body) == 1
        assert body[0]["filename"] == "snap.tar.gz"
        assert body[0]["content_sha256"] == hashlib.sha256(b"orphan-bytes").hexdigest()
        assert body[0]["catalog_version"] == 1
