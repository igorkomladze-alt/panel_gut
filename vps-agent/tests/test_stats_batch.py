from __future__ import annotations

import json
from types import SimpleNamespace

from app.state import AgentState, ClientRecord
from app.stats import collect_and_accumulate_stats


class _CountingDocker:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.calls: list[list[str]] = []

    def is_available(self) -> bool:
        return True

    def _run(self, args: list[str], timeout: int = 8) -> SimpleNamespace:
        self.calls.append(args)
        if "vpspanel-xray" in args:
            return SimpleNamespace(returncode=0, stdout=self.stdout, stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")


def test_collect_stats_uses_single_xray_docker_exec_for_many_clients() -> None:
    state = AgentState()
    state.stack.xray.enabled = True
    state.stack.xray.enable_stats_api = True
    state.stack.hysteria2.enabled = False
    state.stack.amneziawg.enabled = False

    state.clients = [
        ClientRecord(name=f"user{i}", vless_uuid=f"00000000-0000-0000-0000-0000000000{i:02d}")
        for i in range(30)
    ]

    payload = json.dumps(
        {
            "stat": [
                {"name": "user>>>user3@vpspanel.local>>>traffic>>>uplink", "value": 1024},
                {"name": "user>>>user3@vpspanel.local>>>traffic>>>downlink", "value": 4096},
                {"name": "user>>>user7@vpspanel.local>>>online", "value": 2},
            ]
        }
    )
    docker = _CountingDocker(payload)

    stats, changed = collect_and_accumulate_stats(state, docker)  # type: ignore[arg-type]

    xray_calls = [c for c in docker.calls if "vpspanel-xray" in c]
    assert len(xray_calls) == 1, f"Expected 1 docker exec for Xray, got {len(xray_calls)}"
    assert "statsquery" in xray_calls[0]
    assert changed is True

    by_name = {s.name: s for s in stats}
    assert by_name["user3"].online is True
    assert by_name["user3"].active_connections == 1
    assert by_name["user3"].up_bytes == 1024
    assert by_name["user3"].down_bytes == 4096

    assert by_name["user7"].online is True
    assert by_name["user7"].active_connections == 2

    assert by_name["user0"].online is False
    assert by_name["user0"].active_connections == 0
