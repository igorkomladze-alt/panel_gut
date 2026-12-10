from __future__ import annotations

from pathlib import Path

from app.ssh.config_parser import list_ssh_aliases


def test_list_ssh_aliases_skips_wildcards_and_comments(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    cfg.write_text(
        """
# Global defaults
Host *
    ServerAliveInterval 60
    IdentityFile ~/.ssh/id_ed25519

Host vps-lab vps-lab-2 # inline comment
    HostName 198.51.100.42
    User ubuntu
    Port 2222

Match host *.internal
    User admin

Host single-box
    HostName=198.51.100.77
        """.strip(),
        encoding="utf-8",
    )

    entries = list_ssh_aliases(cfg)
    assert [e.alias for e in entries] == ["vps-lab", "vps-lab-2", "single-box"]
    assert entries[0].hostname == "198.51.100.42"
    assert entries[0].user == "ubuntu"
    assert entries[0].port == 2222
    assert entries[2].hostname == "198.51.100.77"
    assert entries[2].port == 22
