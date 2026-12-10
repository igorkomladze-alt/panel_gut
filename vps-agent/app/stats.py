from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from app.docker_ctl import DockerController
from app.state import AgentState


class ClientLiveStat(BaseModel):
    id: str
    name: str
    up_bytes: int
    down_bytes: int
    delta_up_bytes: int = 0
    delta_down_bytes: int = 0
    traffic_reset_epoch: int = 0
    online: bool = False
    active_connections: int = 0
    last_seen_at: str | None = None


def parse_xray_stats_json(raw: str) -> dict[str, tuple[int, int]]:
    """Parse `xray api statsquery --pattern user>>>` JSON into {client_name: (up, down)}."""
    if not raw.strip():
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}

    result: dict[str, list[int]] = {}
    for item in payload.get("stat", []) or []:
        name = str(item.get("name", ""))
        value = int(item.get("value", 0) or 0)
        parts = name.split(">>>")
        if len(parts) != 4 or parts[0] != "user" or parts[2] != "traffic":
            continue
        email = parts[1]
        client_name = email.split("@", 1)[0]
        direction = parts[3]
        pair = result.setdefault(client_name, [0, 0])
        if direction == "uplink":
            pair[0] += value
        elif direction == "downlink":
            pair[1] += value

    return {k: (v[0], v[1]) for k, v in result.items()}


def _query_xray_deltas(docker: DockerController, stats_port: int) -> dict[str, tuple[int, int]]:
    res = docker._run(
        [
            "exec",
            "vpspanel-xray",
            "xray",
            "api",
            "statsquery",
            f"--server=127.0.0.1:{stats_port}",
            "--pattern",
            "user>>>",
            "--reset=true",
        ],
        timeout=8,
    )
    if res.returncode != 0:
        return {}
    return parse_xray_stats_json(res.stdout)


def _query_xray_online(docker: DockerController, stats_port: int, client_name: str) -> int:
    res = docker._run(
        [
            "exec",
            "vpspanel-xray",
            "xray",
            "api",
            "statsonline",
            f"--server=127.0.0.1:{stats_port}",
            "--email",
            f"{client_name}@vpspanel.local",
        ],
        timeout=4,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return 0
    try:
        data = json.loads(res.stdout)
        return int((data.get("stat") or {}).get("value", 0) or 0)
    except (json.JSONDecodeError, AttributeError, ValueError):
        return 0


def _http_json(url: str, secret: str, timeout: float = 2.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"Authorization": secret})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return {}


def _query_hysteria2_stats(listen: str, secret: str) -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
    if not listen:
        return {}, {}
    base = f"http://{listen}"
    traffic_raw = _http_json(f"{base}/traffic?clear=1", secret)
    online_raw = _http_json(f"{base}/online", secret)

    deltas: dict[str, tuple[int, int]] = {}
    for name, vals in traffic_raw.items():
        if isinstance(vals, dict):
            tx = int(vals.get("tx", 0) or 0)
            rx = int(vals.get("rx", 0) or 0)
            deltas[name] = (tx, rx)

    online_counts: dict[str, int] = {}
    for name, count in online_raw.items():
        try:
            online_counts[name] = int(count)
        except (TypeError, ValueError):
            pass

    return deltas, online_counts


def parse_awg_dump(raw: str) -> dict[str, tuple[int, int, int]]:
    """Parse `awg show awg0 dump` / `wg show awg0 dump` output into {public_key: (rx_bytes, tx_bytes, latest_handshake)}."""
    if not raw.strip():
        return {}
    peers: dict[str, tuple[int, int, int]] = {}
    lines = [line for line in raw.splitlines() if line.strip()]
    # First line is the interface header; subsequent lines are peers with >= 8 tab-separated fields:
    # public_key, preshared_key, endpoint, allowed_ips, latest_handshake, transfer_rx, transfer_tx, persistent_keepalive
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        pub_key = parts[0].strip()
        if not pub_key:
            continue
        try:
            latest_handshake = int(parts[4] or 0)
            rx_bytes = int(parts[5] or 0)
            tx_bytes = int(parts[6] or 0)
        except ValueError:
            continue
        peers[pub_key] = (rx_bytes, tx_bytes, latest_handshake)
    return peers


def _query_amneziawg_stats(docker: DockerController) -> dict[str, tuple[int, int, int]]:
    for binary in ("awg", "wg"):
        res = docker._run(
            ["exec", "vpspanel-amneziawg", binary, "show", "awg0", "dump"],
            timeout=6,
        )
        if res.returncode == 0 and res.stdout.strip():
            return parse_awg_dump(res.stdout)
    return {}


def collect_and_accumulate_stats(
    state: AgentState,
    docker: DockerController,
) -> tuple[list[ClientLiveStat], bool]:
    """Pull deltas from Xray, Hysteria2 & AmneziaWG, accumulate into state.clients, and return live stats."""
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    now_ts = int(now_dt.timestamp())
    xray_deltas: dict[str, tuple[int, int]] = {}
    if state.stack.xray.enabled and state.stack.xray.enable_stats_api and docker.is_available():
        xray_deltas = _query_xray_deltas(docker, state.stack.xray.stats_api_port)

    hy2_deltas: dict[str, tuple[int, int]] = {}
    hy2_online: dict[str, int] = {}
    if state.stack.hysteria2.enabled:
        hy2_deltas, hy2_online = _query_hysteria2_stats(
            state.stack.hysteria2.traffic_stats_listen,
            state.stack.hysteria2.traffic_stats_secret,
        )

    awg_peers: dict[str, tuple[int, int, int]] = {}
    if state.stack.amneziawg.enabled and docker.is_available():
        awg_peers = _query_amneziawg_stats(docker)

    changed = False
    results: list[ClientLiveStat] = []

    for client in state.clients:
        x_up, x_down = xray_deltas.get(client.name, (0, 0))
        h_up, h_down = hy2_deltas.get(client.name, (0, 0))

        awg_up = 0
        awg_down = 0
        awg_conns = 0
        if client.awg_public_key and client.awg_public_key in awg_peers:
            rx_total, tx_total, latest_hs = awg_peers[client.awg_public_key]
            # Server RX = client upload; Server TX = client download
            awg_up = (
                rx_total - client.awg_last_rx_bytes
                if rx_total >= client.awg_last_rx_bytes
                else rx_total
            )
            awg_down = (
                tx_total - client.awg_last_tx_bytes
                if tx_total >= client.awg_last_tx_bytes
                else tx_total
            )
            if client.awg_last_rx_bytes != rx_total or client.awg_last_tx_bytes != tx_total:
                client.awg_last_rx_bytes = rx_total
                client.awg_last_tx_bytes = tx_total
                changed = True
            if latest_hs > 0 and (now_ts - latest_hs) <= 180:
                awg_conns = 1

        d_up = x_up + h_up + awg_up
        d_down = x_down + h_down + awg_down

        if d_up > 0 or d_down > 0:
            client.traffic_up_bytes += d_up
            client.traffic_down_bytes += d_down
            client.last_seen_at = now_iso
            changed = True

        conns = hy2_online.get(client.name, 0) + awg_conns
        if state.stack.xray.enabled and state.stack.xray.enable_stats_api and docker.is_available():
            conns += _query_xray_online(docker, state.stack.xray.stats_api_port, client.name)

        is_online = conns > 0 or d_up > 0 or d_down > 0
        if is_online and client.last_seen_at != now_iso:
            client.last_seen_at = now_iso
            changed = True
        if client.online != is_online:
            client.online = is_online
            changed = True

        results.append(
            ClientLiveStat(
                id=client.id,
                name=client.name,
                up_bytes=client.traffic_up_bytes,
                down_bytes=client.traffic_down_bytes,
                delta_up_bytes=d_up,
                delta_down_bytes=d_down,
                traffic_reset_epoch=client.traffic_reset_epoch,
                online=is_online,
                active_connections=conns,
                last_seen_at=client.last_seen_at,
            )
        )

    return results, changed
