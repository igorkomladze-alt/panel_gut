# GutPanel

[Русский](README.md)

A local control panel for your own VPS fleet: SSH tunnels, live telemetry, client access and multi-subscriptions, cascades with auto-failover, split-tunneling, and backups. The panel runs locally and never exposes an admin interface to the public internet. MIT license.

![Fleet overview](docs/screens/overview.png)

## Features

- **No public admin surface:** the backend listens only on `127.0.0.1`, and each VPS agent binds strictly to `127.0.0.1:7777` over an SSH tunnel (or a Unix socket when the panel and agent share a VPS).
- **Fleet overview & node inspector:** real-time SSE telemetry across all nodes, service status, latency sparklines, and a slide-over inspector drawer for quick restarts and metrics.
- **Protocols & stealth:** VLESS (REALITY TCP Vision & XHTTP), Hysteria2, AmneziaWG, self-steal, decoy websites, TCP BBR, and automated Let's Encrypt TLS.
- **Clients & multi-subscriptions:** shared client directory, unified subscription domain, selective per-client server/cascade access, expiry and traffic quotas, and a self-contained HTML subscription page with QR codes and app guides.
- **Cascades & auto-failover:** multiple isolated cascade chains on a single entry node over VLESS REALITY Vision, category routing, and automatic failover when an entry or exit node degrades.
- **Operations:** split-tunneling rules for Happ and Keenetic XKeen, `/opt/vpspanel/data` backups, fleet diagnostics, background Watchdog alerts, and an optional Telegram bot.

## Quick start

macOS, in Terminal:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/install-macos.sh" -o "$script" && bash < "$script"
)
```

Linux, in an SSH session:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/install-vps.sh" -o "$script" && bash < "$script"
)
```

On Linux, open the panel through the SSH forward printed by the installer.
Sign in as `gutpanel` with the password in `state/panel-password` on the VPS.
The installer prints the full file path. Updates keep the same password.

### Panel requirements

Python 3.12, Node.js, npm, and uv. The same on macOS and Linux. The panel does not require Ubuntu and does not require KVM. If a package is missing, the installer names only that package and asks before installing it. Ports 80 and 443 are not required for the panel.

### Agent requirements

Ubuntu 22.04 or 24.04 and KVM.

When the panel and agent share a VPS, the “This VPS” entry connects through a Unix socket.
After updating the panel from an older release, update the local agent too. Run
`app/vps-agent/install.sh` as root from the panel's installation directory.

<details>
<summary>Update and removal</summary>

The commands load their code from the specified release tag. If an update is interrupted, run the same command again.
The installer restores the previous version and saved data before retrying.

Update on macOS. Settings and added servers are kept.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/update-macos.sh" -o "$script" && bash < "$script"
)
```

Update on Linux. Settings and added servers are kept.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/update-vps.sh" -o "$script" && bash < "$script"
)
```

Remove from macOS. The default, including Enter, keeps the data.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/uninstall-macos.sh" -o "$script" && bash < "$script"
)
```

Remove from Linux. The default, including Enter, keeps the data.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/uninstall-vps.sh" -o "$script" && bash < "$script"
)
```

</details>

<details>
<summary>More screens</summary>

#### Node inspector
![Node inspector](docs/screens/inspector.png)

#### Clients & multi-subscriptions
![Clients and access](docs/screens/accesses.png)

#### Subscription web page
![Subscription web page](docs/screens/subpage.png)

#### Cascades (multi-hop chains)
![Cascades](docs/screens/cascade.png)

#### Split-tunneling & Keenetic XKeen
![Routing](docs/screens/routing.png)

#### Fleet diagnostics
![Diagnostics](docs/screens/diagnostics.png)

#### Tools & backups
![Tools and backups](docs/screens/tools.png)

</details>
