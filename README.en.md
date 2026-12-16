# GutPanel

[Русский](README.md)

A panel for your own VPS: SSH, monitoring, backups and client access. Available only from this computer. MIT license.

![Overview](docs/screens/overview.png)

## Quick start

macOS, in Terminal:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/install-macos.sh" -o "$script" && bash < "$script"
)
```

Linux, in an SSH session:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/install-vps.sh" -o "$script" && bash < "$script"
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
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/update-macos.sh" -o "$script" && bash < "$script"
)
```

Update on Linux. Settings and added servers are kept.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/update-vps.sh" -o "$script" && bash < "$script"
)
```

Remove from macOS. The default, including Enter, keeps the data.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/uninstall-macos.sh" -o "$script" && bash < "$script"
)
```

Remove from Linux. The default, including Enter, keeps the data.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/uninstall-vps.sh" -o "$script" && bash < "$script"
)
```

</details>

<details>
<summary>More screens</summary>

![Routing](docs/screens/routing.png)

![Tools and backups](docs/screens/tools.png)

![Diagnostics](docs/screens/diagnostics.png)

</details>
